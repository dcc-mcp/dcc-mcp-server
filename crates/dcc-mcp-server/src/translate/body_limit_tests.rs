//! Regression and concurrency tests for HTTP request body size limits on `translate`.

use std::net::SocketAddr;
use std::sync::Arc;
use std::time::Duration;

use futures_util::stream;
use serde_json::{Value, json};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tokio::task::JoinHandle;

use super::*;

const MAX_RESPONSE_HEADER_BYTES: usize = 64 * 1024;
const RESPONSE_HEADER_TIMEOUT: Duration = Duration::from_secs(15);
const CHUNK_SIZE_BYTES: usize = 64 * 1024;

struct ParsedResponseHeaders {
    status_line: String,
    headers: Vec<(String, String)>,
}

impl ParsedResponseHeaders {
    fn header(&self, name: &str) -> Option<&str> {
        self.headers
            .iter()
            .find(|(k, _)| k.eq_ignore_ascii_case(name))
            .map(|(_, v)| v.as_str())
    }
}

/// Read HTTP/1.1 response headers up to `\r\n\r\n` with byte and time bounds.
///
/// Any read error (including `WSAECONNABORTED` / OS error 10053) or premature
/// EOF before the complete header terminator is returned as an error and must
/// never be treated as an accepted 413 response.
async fn read_http_response_headers(
    reader: &mut tokio::net::tcp::OwnedReadHalf,
    timeout: Duration,
    max_bytes: usize,
) -> Result<ParsedResponseHeaders, String> {
    let mut buf = Vec::new();
    let mut chunk = [0u8; 4096];
    let deadline = tokio::time::Instant::now() + timeout;

    let header_end = loop {
        let remaining = deadline.saturating_duration_since(tokio::time::Instant::now());
        if remaining.is_zero() {
            return Err("timed out waiting for complete HTTP response headers".to_string());
        }
        let n = tokio::time::timeout(remaining, reader.read(&mut chunk))
            .await
            .map_err(|_| "timed out waiting for complete HTTP response headers".to_string())?
            .map_err(|err| format!("failed reading HTTP response headers: {err}"))?;
        if n == 0 {
            return Err(format!(
                "unexpected EOF before complete HTTP response headers (received {} bytes)",
                buf.len()
            ));
        }
        buf.extend_from_slice(&chunk[..n]);
        if let Some(pos) = buf.windows(4).position(|w| w == b"\r\n\r\n") {
            break pos;
        }
        if buf.len() > max_bytes {
            return Err(format!(
                "HTTP response headers exceeded {max_bytes}-byte bound"
            ));
        }
    };

    let raw = std::str::from_utf8(&buf[..header_end])
        .map_err(|err| format!("HTTP response headers are not valid UTF-8: {err}"))?;
    let mut lines = raw.split("\r\n");
    let status_line = lines
        .next()
        .ok_or_else(|| "missing HTTP status line".to_string())?
        .to_string();
    let headers = lines
        .filter_map(|line| {
            let (name, value) = line.split_once(':')?;
            Some((name.trim().to_ascii_lowercase(), value.trim().to_string()))
        })
        .collect();
    Ok(ParsedResponseHeaders {
        status_line,
        headers,
    })
}

fn assert_payload_too_large_with_cors(resp: &ParsedResponseHeaders, context: &str) {
    assert!(
        resp.status_line.starts_with("HTTP/1.1 413 "),
        "{context}: expected HTTP/1.1 413, got: {}",
        resp.status_line
    );
    assert_eq!(
        resp.header("access-control-allow-origin"),
        Some("*"),
        "{context}: 413 response must keep CORS headers"
    );
}

async fn spawn_translate_router(
    limit: Option<usize>,
    expose_sse: bool,
) -> (SocketAddr, JoinHandle<()>, JoinHandle<()>) {
    let (tx, mut rx) = mpsc::channel::<BridgeRequest>(128);
    let responder = tokio::spawn(async move {
        while let Some(req) = rx.recv().await {
            if let Some(resp_tx) = req.response_tx {
                let (id, padding) = match req.message {
                    JsonRpcMessage::Request(r) => {
                        let padding = r
                            .params
                            .as_ref()
                            .and_then(|p| p.get("arguments"))
                            .and_then(|a| a.get("padding"))
                            .and_then(Value::as_str)
                            .map(str::to_owned);
                        (r.id, padding)
                    }
                    _ => (None, None),
                };
                let result = match padding {
                    Some(padding) => json!({"ok": true, "padding": padding}),
                    None => json!({"ok": true}),
                };
                let _ = resp_tx.send(JsonRpcResponse {
                    jsonrpc: "2.0".to_string(),
                    id,
                    result: Some(result),
                    error: None,
                });
            }
        }
    });

    let bridge = StdioBridge {
        inner: Arc::new(StdioBridgeInner {
            tx,
            response_timeout: Some(Duration::from_secs(5)),
            next_owner: AtomicU64::new(0),
            pending: Arc::new(Mutex::new(HashMap::new())),
        }),
    };
    let state = BridgeState { bridge, expose_sse };
    let app = match limit {
        Some(bytes) => build_router_with_body_limit(state, bytes),
        None => build_router(state),
    };

    let listener = TcpListener::bind("127.0.0.1:0")
        .await
        .expect("bind translate test listener");
    let addr = listener.local_addr().unwrap();
    let server = tokio::spawn(async move {
        axum::serve(listener, app).await.unwrap();
    });
    (addr, server, responder)
}

fn padded_rpc_request(id: usize, dcc: &str, target_bytes: usize) -> String {
    let mut body = json!({
        "jsonrpc": "2.0",
        "id": id,
        "method": "tools/call",
        "params": {
            "name": format!("{dcc}__ping"),
            "arguments": {"padding": ""}
        }
    });
    let overhead = body.to_string().len();
    let pad = target_bytes
        .checked_sub(overhead)
        .expect("target_bytes smaller than JSON overhead");
    body["params"]["arguments"]["padding"] = json!("x".repeat(pad));
    let encoded = body.to_string();
    assert_eq!(encoded.len(), target_bytes);
    encoded
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn boundary_1024_enforces_limit_on_mcp_and_sse_with_cors_headers() {
    let limit = 1024;
    let (addr, server, responder) = spawn_translate_router(Some(limit), true).await;
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(10))
        .build()
        .unwrap();

    for path in ["/mcp", "/sse"] {
        let url = format!("http://{addr}{path}");
        let ok_resp = client
            .post(&url)
            .header("content-type", "application/json")
            .header("origin", "http://localhost:3000")
            .body(padded_rpc_request(1, "maya", limit))
            .send()
            .await
            .unwrap();
        assert_eq!(ok_resp.status(), reqwest::StatusCode::OK);
        let body: Value = ok_resp.json().await.unwrap();
        assert_eq!(body["result"]["ok"], true);

        let err_resp = client
            .post(&url)
            .header("content-type", "application/json")
            .header("origin", "http://localhost:3000")
            .body(padded_rpc_request(2, "maya", limit + 1))
            .send()
            .await
            .unwrap();
        assert_eq!(
            err_resp.status(),
            reqwest::StatusCode::PAYLOAD_TOO_LARGE,
            "expected 413 on {path}"
        );
        assert_eq!(
            err_resp
                .headers()
                .get("access-control-allow-origin")
                .and_then(|v| v.to_str().ok()),
            Some("*"),
            "413 response on {path} must keep CORS headers"
        );
    }

    server.abort();
    responder.abort();
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn default_4mib_accepts_2_5mib_and_exact_4mib_with_echo() {
    assert_eq!(DEFAULT_MAX_REQUEST_BODY_BYTES, 4 * 1024 * 1024);
    let (addr, server, responder) = spawn_translate_router(None, false).await;
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(20))
        .build()
        .unwrap();
    let url = format!("http://{addr}/mcp");

    let two_point_five_mib = 2 * 1024 * 1024 + 512 * 1024;
    for (id, size) in [
        (10usize, two_point_five_mib),
        (11usize, DEFAULT_MAX_REQUEST_BODY_BYTES),
    ] {
        let payload = padded_rpc_request(id, "blender", size);
        let expected_padding =
            serde_json::from_str::<Value>(&payload).unwrap()["params"]["arguments"]["padding"]
                .as_str()
                .unwrap()
                .to_owned();
        let ok_resp = client
            .post(&url)
            .header("content-type", "application/json")
            .body(payload)
            .send()
            .await
            .unwrap();
        assert_eq!(
            ok_resp.status(),
            reqwest::StatusCode::OK,
            "expected HTTP 200 for {size}-byte body"
        );
        let body: Value = ok_resp.json().await.unwrap();
        assert_eq!(body["result"]["ok"], true);
        assert_eq!(
            body["result"]["padding"].as_str(),
            Some(expected_padding.as_str()),
            "expected exact padding echo for {size}-byte body"
        );
    }

    server.abort();
    responder.abort();
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn default_4mib_rejects_content_length_4mib_plus_1_with_cors() {
    assert_eq!(DEFAULT_MAX_REQUEST_BODY_BYTES, 4 * 1024 * 1024);
    let (addr, server, responder) = spawn_translate_router(None, false).await;

    let payload_len = DEFAULT_MAX_REQUEST_BODY_BYTES + 1;
    let stream = TcpStream::connect(addr).await.unwrap();
    let (mut reader, mut writer) = stream.into_split();
    let header = format!(
        "POST /mcp HTTP/1.1\r\nHost: {addr}\r\nOrigin: http://localhost:3000\r\nContent-Type: application/json\r\nContent-Length: {payload_len}\r\nConnection: close\r\n\r\n"
    );
    writer.write_all(header.as_bytes()).await.unwrap();

    let resp = read_http_response_headers(
        &mut reader,
        RESPONSE_HEADER_TIMEOUT,
        MAX_RESPONSE_HEADER_BYTES,
    )
    .await
    .expect("content-length 4 MiB + 1 must return complete HTTP 413 headers");
    assert_payload_too_large_with_cors(&resp, "content-length 4 MiB + 1");

    drop(writer);
    server.abort();
    responder.abort();
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn default_4mib_rejects_chunked_4mib_plus_1_with_cors() {
    assert_eq!(DEFAULT_MAX_REQUEST_BODY_BYTES, 4 * 1024 * 1024);
    let (addr, server, responder) = spawn_translate_router(None, false).await;

    let payload = padded_rpc_request(12, "blender", DEFAULT_MAX_REQUEST_BODY_BYTES + 1);
    let stream = TcpStream::connect(addr).await.unwrap();
    let (mut reader, mut writer) = stream.into_split();
    let header = format!(
        "POST /mcp HTTP/1.1\r\nHost: {addr}\r\nOrigin: http://localhost:3000\r\nContent-Type: application/json\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
    );
    writer.write_all(header.as_bytes()).await.unwrap();

    let (stop_tx, mut stop_rx) = tokio::sync::watch::channel(false);
    let write_task = tokio::spawn(async move {
        let mut offset = 0usize;
        let bytes = payload.as_bytes();
        while offset < bytes.len() {
            if *stop_rx.borrow() {
                return;
            }
            let end = (offset + CHUNK_SIZE_BYTES).min(bytes.len());
            let chunk_header = format!("{:x}\r\n", end - offset);
            let write_chunk = async {
                writer.write_all(chunk_header.as_bytes()).await?;
                writer.write_all(&bytes[offset..end]).await?;
                writer.write_all(b"\r\n").await
            };
            tokio::select! {
                _ = stop_rx.changed() => return,
                res = write_chunk => {
                    if res.is_err() {
                        return;
                    }
                }
            }
            offset = end;
        }
        if *stop_rx.borrow() {
            return;
        }
        let _ = tokio::select! {
            _ = stop_rx.changed() => return,
            res = writer.write_all(b"0\r\n\r\n") => res,
        };
    });

    let resp = read_http_response_headers(
        &mut reader,
        RESPONSE_HEADER_TIMEOUT,
        MAX_RESPONSE_HEADER_BYTES,
    )
    .await;
    let _ = stop_tx.send(true);
    let _ = tokio::time::timeout(Duration::from_secs(2), write_task).await;

    let resp = resp.expect("chunked 4 MiB + 1 must return complete HTTP 413 headers");
    assert_payload_too_large_with_cors(&resp, "chunked 4 MiB + 1");

    server.abort();
    responder.abort();
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn chunked_streaming_body_over_limit_returns_413() {
    let limit = 1024;
    let (addr, server, responder) = spawn_translate_router(Some(limit), false).await;
    let client = reqwest::Client::builder()
        .timeout(Duration::from_secs(10))
        .build()
        .unwrap();
    let url = format!("http://{addr}/mcp");

    for bytes in [limit, limit + 1] {
        let payload = padded_rpc_request(bytes, "photoshop", bytes);
        let chunks: Vec<Result<Vec<u8>, std::io::Error>> = payload
            .into_bytes()
            .chunks(128)
            .map(|c| Ok(c.to_vec()))
            .collect();
        let resp = client
            .post(&url)
            .header("content-type", "application/json")
            .body(reqwest::Body::wrap_stream(stream::iter(chunks)))
            .send()
            .await
            .unwrap();
        assert_eq!(
            resp.status(),
            if bytes > limit {
                reqwest::StatusCode::PAYLOAD_TOO_LARGE
            } else {
                reqwest::StatusCode::OK
            },
            "chunked body of {bytes} bytes"
        );
    }

    server.abort();
    responder.abort();
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn concurrent_multi_dcc_stress_test() {
    let limit = 2048;
    let (addr, server, responder) = spawn_translate_router(Some(limit), false).await;
    let client = Arc::new(
        reqwest::Client::builder()
            .timeout(Duration::from_secs(15))
            .build()
            .unwrap(),
    );
    let url = format!("http://{addr}/mcp");
    let dccs = ["maya", "blender", "photoshop"];

    let mut tasks = Vec::new();
    for i in 0..36usize {
        let client = Arc::clone(&client);
        let url = url.clone();
        let dcc = dccs[i % dccs.len()];
        let oversized = i % 2 == 1;
        tasks.push(tokio::spawn(async move {
            let size = if oversized { limit + 64 } else { 512 };
            let resp = client
                .post(&url)
                .header("content-type", "application/json")
                .body(padded_rpc_request(i + 1, dcc, size))
                .send()
                .await
                .unwrap();
            (oversized, resp.status())
        }));
    }

    for task in tasks {
        let (oversized, status) = task.await.unwrap();
        if oversized {
            assert_eq!(status, reqwest::StatusCode::PAYLOAD_TOO_LARGE);
        } else {
            assert_eq!(status, reqwest::StatusCode::OK);
        }
    }

    server.abort();
    responder.abort();
}
