//! Downloading the installer of the latest release.
//!
//! What comes out of here is executed, so nothing the page says is taken
//! on trust: the page names a file, and it is run only when GitHub lists
//! that file in this project's latest release and the bytes that arrived
//! have the SHA-256 GitHub published for it. Asking for the LATEST
//! release also means an old installer cannot be brought back.

use serde::Serialize;
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::fs::File;
use std::io::Write;
use std::path::PathBuf;
use std::time::Duration;
use tauri_plugin_http::reqwest;

const LATEST: &str =
    "https://api.github.com/repos/joshuarodriguez82/meeting-recorder-v2/releases/latest";
const DOWNLOADS: &str =
    "https://github.com/joshuarodriguez82/meeting-recorder-v2/releases/download/";
/// Download folders start with this, so that old ones can be removed.
const FOLDER: &str = "MeetingRecorder-Update-";
/// The installer is a few megabytes. This only bounds what a wrong
/// answer could write to disk.
const MAX_BYTES: u64 = 1 << 30;

#[derive(Debug, Serialize, PartialEq)]
pub struct UpdateError {
    /// "unverified": do not use this file, by any route.
    /// "unavailable": it could not be fetched; the browser may manage.
    pub kind: &'static str,
    pub message: String,
}

fn unverified(message: impl Into<String>) -> UpdateError {
    UpdateError { kind: "unverified", message: message.into() }
}

pub fn unavailable(message: impl std::fmt::Display) -> UpdateError {
    UpdateError { kind: "unavailable", message: message.to_string() }
}

#[derive(Debug)]
struct Installer {
    name: String,
    url: String,
    sha256: String,
    size: u64,
}

/// The installer at `url`, as GitHub's answer about the latest release
/// describes it.
fn installer_in(release: &Value, url: &str) -> Result<Installer, UpdateError> {
    let no_entries = Vec::new();
    let asset = release["assets"]
        .as_array()
        .unwrap_or(&no_entries)
        .iter()
        .find(|a| a["browser_download_url"].as_str() == Some(url))
        .filter(|_| url.starts_with(DOWNLOADS))
        .ok_or_else(|| unverified("That file is not part of the latest release."))?;

    let name = asset["name"].as_str().unwrap_or_default();
    let plain = name
        .chars()
        .all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | '_'));
    let installer = [".exe", ".msi"]
        .iter()
        .any(|ext| name.to_ascii_lowercase().ends_with(ext));
    if !plain || !installer {
        return Err(unverified(format!("{name:?} is not an installer.")));
    }

    let sha256 = asset["digest"]
        .as_str()
        .and_then(|d| d.strip_prefix("sha256:"))
        .filter(|d| d.len() == 64 && d.chars().all(|c| c.is_ascii_hexdigit()))
        .ok_or_else(|| unavailable("GitHub lists no checksum for this file."))?;
    let size = asset["size"].as_u64().unwrap_or(0);
    if size == 0 || size > MAX_BYTES {
        return Err(unavailable("GitHub lists no plausible size for this file."));
    }
    Ok(Installer {
        name: name.to_string(),
        url: url.to_string(),
        sha256: sha256.to_ascii_lowercase(),
        size,
    })
}

/// Writes what arrives and refuses it at the end unless every byte is
/// the published one.
struct Checked {
    out: File,
    hash: Sha256,
    left: u64,
    sha256: String,
}

impl Checked {
    fn new(out: File, installer: &Installer) -> Self {
        Self {
            out,
            hash: Sha256::new(),
            left: installer.size,
            sha256: installer.sha256.clone(),
        }
    }

    fn write(&mut self, bytes: &[u8]) -> Result<(), UpdateError> {
        self.left = self
            .left
            .checked_sub(bytes.len() as u64)
            .ok_or_else(|| unverified("The download is larger than the published file."))?;
        self.hash.update(bytes);
        self.out.write_all(bytes).map_err(unavailable)
    }

    fn finish(self) -> Result<(), UpdateError> {
        if self.left != 0 {
            return Err(unavailable("The download was cut off."));
        }
        if format!("{:x}", self.hash.finalize()) != self.sha256 {
            return Err(unverified(
                "The download does not match the checksum of the release.",
            ));
        }
        // Closed before the installer is started: Windows will not run a
        // file that is still open for writing.
        self.out.sync_all().map_err(unavailable)
    }
}

/// Fetch the installer at `url` into a new folder of its own, and return
/// its path once it is proven to be the published file.
pub async fn fetch_installer(url: &str) -> Result<PathBuf, UpdateError> {
    remove_old_downloads();
    let client = reqwest::Client::builder()
        .https_only(true) // redirects included
        .user_agent("meeting-recorder")
        .connect_timeout(Duration::from_secs(15))
        .read_timeout(Duration::from_secs(60))
        .build()
        .map_err(unavailable)?;

    let about = client
        .get(LATEST)
        .header("Accept", "application/vnd.github+json")
        .send()
        .await
        .and_then(|r| r.error_for_status())
        .map_err(unavailable)?
        .text()
        .await
        .map_err(unavailable)?;
    let installer = installer_in(
        &serde_json::from_str(&about).map_err(unavailable)?, url)?;

    // A name nobody can guess, readable by this user only. A fixed name
    // in the temp folder can be prepared, or swapped, by any program.
    let folder = tempfile::Builder::new()
        .prefix(FOLDER)
        .tempdir()
        .map_err(unavailable)?;
    let path = folder.path().join(&installer.name);
    let file = File::create_new(&path).map_err(unavailable)?;
    let mut checked = Checked::new(file, &installer);
    let mut answer = client
        .get(&installer.url)
        .send()
        .await
        .and_then(|r| r.error_for_status())
        .map_err(unavailable)?;
    while let Some(bytes) = answer.chunk().await.map_err(unavailable)? {
        checked.write(&bytes)?;
    }
    checked.finish()?;
    // Until here the folder is deleted on every way out.
    let _ = folder.keep();
    Ok(path)
}

/// The installer runs after this app has closed, so its folder can only
/// be cleaned up the next time. One that is still running stays: Windows
/// refuses to delete it.
fn remove_old_downloads() {
    let Ok(entries) = std::fs::read_dir(std::env::temp_dir()) else {
        return;
    };
    for entry in entries.flatten() {
        if entry.file_name().to_string_lossy().starts_with(FOLDER) {
            let _ = match entry.file_type() {
                Ok(t) if t.is_dir() => std::fs::remove_dir_all(entry.path()),
                _ => std::fs::remove_file(entry.path()),
            };
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// GitHub's answer for v2.91.1, without the uploader and the
    /// download counts.
    fn release() -> Value {
        serde_json::from_str(include_str!("fixtures/latest_release.json")).unwrap()
    }

    fn setup_url() -> String {
        format!("{DOWNLOADS}v2.91.1/Meeting.Recorder_2.91.1_x64-setup.exe")
    }

    #[test]
    fn the_published_installer_is_accepted() {
        let i = installer_in(&release(), &setup_url()).unwrap();
        assert_eq!(i.name, "Meeting.Recorder_2.91.1_x64-setup.exe");
        assert_eq!(i.sha256.len(), 64);
        assert_eq!(i.size, 7352450);
        let msi = setup_url().replace("x64-setup.exe", "x64_en-US.msi");
        assert!(installer_in(&release(), &msi).is_ok());
    }

    #[test]
    fn anything_else_is_refused() {
        for url in [
            "https://example.com/setup.exe",
            "http://github.com/joshuarodriguez82/meeting-recorder-v2/releases/download/v2.91.1/Meeting.Recorder_2.91.1_x64-setup.exe",
            // Another project, and this project's older release.
            "https://github.com/acme/tool/releases/download/v1/setup.exe",
            &setup_url().replace("2.91.1", "2.28.0"),
            // Same file, dressed up.
            &format!("{}?x=1", setup_url()),
            &format!("{}'; calc; '", setup_url()),
            "",
        ] {
            let refused = installer_in(&release(), url).unwrap_err();
            assert_eq!(refused.kind, "unverified", "{url}");
        }
    }

    #[test]
    fn a_file_of_the_release_that_is_no_installer_is_refused() {
        let zip = format!("{DOWNLOADS}v2.91.1/chrome-extension.zip");
        assert_eq!(installer_in(&release(), &zip).unwrap_err().kind, "unverified");
    }

    #[test]
    fn an_entry_that_points_elsewhere_or_has_an_odd_name_is_refused() {
        let mut elsewhere = release();
        elsewhere["assets"][2]["browser_download_url"] =
            "https://example.com/setup.exe".into();
        assert!(installer_in(&elsewhere, "https://example.com/setup.exe").is_err());

        let mut odd = release();
        odd["assets"][2]["name"] = "..\\..\\Startup\\setup.exe".into();
        assert!(installer_in(&odd, &setup_url()).is_err());
    }

    #[test]
    fn without_a_checksum_the_file_is_not_run() {
        for digest in [Value::Null, "".into(), "sha256:".into(), "md5:abc".into()] {
            let mut release = release();
            release["assets"][2]["digest"] = digest;
            let refused = installer_in(&release, &setup_url()).unwrap_err();
            assert_eq!(refused.kind, "unavailable");
        }
    }

    /// `write` in `parts`, against a published file with these bytes.
    fn receive(published: &[u8], parts: &[&[u8]]) -> Result<Vec<u8>, UpdateError> {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("setup.exe");
        let installer = Installer {
            name: "setup.exe".into(),
            url: String::new(),
            sha256: format!("{:x}", Sha256::digest(published)),
            size: published.len() as u64,
        };
        let mut checked =
            Checked::new(File::create_new(&path).unwrap(), &installer);
        for part in parts {
            checked.write(part)?;
        }
        checked.finish()?;
        Ok(std::fs::read(path).unwrap())
    }

    #[test]
    fn the_bytes_have_to_be_the_published_ones() {
        assert_eq!(receive(b"installer", &[b"inst", b"aller"]).unwrap(), b"installer");
        assert_eq!(receive(b"installer", &[b"evil....."]).unwrap_err().kind, "unverified");
        assert_eq!(
            receive(b"installer", &[b"installer", b"+more"]).unwrap_err().kind,
            "unverified"
        );
        assert_eq!(receive(b"installer", &[b"inst"]).unwrap_err().kind, "unavailable");
    }
}
