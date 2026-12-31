//! Exercise a separately versioned Server through its actual CLI and HTTP boundary.

#![cfg(all(feature = "gateway-auto", feature = "gateway-daemon"))]

use std::net::TcpListener;
use std::path::Path;
use std::process::Stdio;
use std::time::Duration;

use dcc_mcp_transport::discovery::file_registry::FileRegistry;
use dcc_mcp_transport::discovery::types::{SERVER_BINARY_VERSION_METADATA_KEY, ServiceKey};
use serde_json::{Value, json};
use tokio::process::{Child, Command};
use uuid::Uuid;

fn spawn(root: &Path, args: &[&str]) -> Child {
    let mut cmd = Command::new(env!("CARGO_BIN_EXE_dcc-mcp-server"));
    for (key, _) in std::env::vars_os() {
        if key.to_string_lossy().starts_with("DCC_MCP_") {
            cmd.env_remove(key);
        }
    }
    cmd.current_dir(root)
        .env("HOME", root)
        .env("USERPROFILE", root)
        .env("DCC_MCP_REGISTRY_DIR", root)
        .env("DCC_MCP_DISABLE_DEFAULT_SKILL_PATHS", "1")
        .args(args)
        .arg("--registry-dir")
        .arg(root)
        .stdout(Stdio::null())
        .kill_on_drop(true)
        .spawn()
        .expect("start isolated Server process")
}

async fn wait_for_sidecar(client: &reqwest::Client, url: &str, instance: Uuid) -> Value {
    let id = instance.to_string();
    tokio::time::timeout(Duration::from_secs(20), async {
        loop {
            if let Ok(response) = client.get(url).send().await
                && response.status().is_success()
                && let Ok(body) = response.json::<Value>().await
                && let Some(rows) = body["instances"].as_array()
                && let Some(row) = rows
                    .iter()
                    .find(|row| row["instance_id"] == id && row["dispatch"]["ready"] == true)
            {
                assert_eq!(rows.len(), 1, "recovery must not duplicate the instance");
                return row.clone();
            }
            tokio::time::sleep(Duration::from_millis(100)).await;
        }
    })
    .await
    .expect("gateway must rediscover the live sidecar within four heartbeat intervals")
}

#[tokio::test]
async fn gateway_restart_recovers_the_same_sidecar_and_binary_identity() {
    let temp = tempfile::tempdir().unwrap();
    let socket = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = socket.local_addr().unwrap().port().to_string();
    drop(socket);
    let gateway = || {
        spawn(
            temp.path(),
            &[
                "gateway",
                "--host",
                "127.0.0.1",
                "--port",
                &port,
                "--remote-port",
                "0",
                "--no-admin",
                "--gateway-persist",
            ],
        )
    };
    let instance_id = Uuid::new_v4();
    let mut first = gateway();
    // The stub isolates the host transport. Registry, gateway and MCP are real.
    let mut sidecar = spawn(
        temp.path(),
        &[
            "sidecar",
            "--dcc",
            "blender",
            "--instance-id",
            &instance_id.to_string(),
            "--app-version",
            "4.5.1",
            "--adapter-version",
            "0.9.3",
            "--watch-pid",
            &std::process::id().to_string(),
            "--host-rpc",
            "stub://localhost",
            "--allow-stub-dispatch-ready",
            "--gateway-port",
            "0",
            "--no-ensure-gateway",
        ],
    );
    let client = reqwest::Client::builder()
        .no_proxy()
        .timeout(Duration::from_secs(3))
        .build()
        .unwrap();
    let url = format!("http://127.0.0.1:{port}/v1/instances");
    let before = wait_for_sidecar(&client, &url, instance_id).await;
    first.kill().await.unwrap();
    // A restart alone can leave the row intact. Force the exact eviction that
    // requires a fresh registration, using only this test's private registry.
    let key = ServiceKey {
        dcc_type: "blender".into(),
        instance_id,
    };
    let removed = FileRegistry::new(temp.path())
        .unwrap()
        .deregister(&key)
        .unwrap();
    assert!(removed.is_some());
    let mut replacement = gateway();
    let after = wait_for_sidecar(&client, &url, instance_id).await;
    assert_eq!(after["mcp_url"], before["mcp_url"]);
    assert_eq!(after["pid"], sidecar.id().unwrap());
    assert_eq!(after["host_pid"], std::process::id());
    assert_eq!(after["version"], "4.5.1");
    assert_eq!(after["adapter_version"], "0.9.3");
    assert_eq!(
        after["metadata"][SERVER_BINARY_VERSION_METADATA_KEY],
        env!("CARGO_PKG_VERSION")
    );

    let response = client
        .post(after["mcp_url"].as_str().unwrap())
        .json(&json!({"jsonrpc": "2.0", "id": 12, "method": "initialize",
                      "params": {"protocolVersion": "2025-03-26"}}))
        .send()
        .await
        .unwrap()
        .error_for_status()
        .unwrap()
        .json::<Value>()
        .await
        .unwrap();
    assert_eq!(response["id"], 12);
    assert_eq!(
        response["result"]["serverInfo"]["version"],
        env!("CARGO_PKG_VERSION")
    );
    sidecar.kill().await.unwrap();
    replacement.kill().await.unwrap();
}
