//! macOS Calendar bridge.
//!
//! This module is the "right fix" for the EventKit / TCC subprocess
//! attribution bug. Background, since this trips everyone:
//!
//! Python lives at `~/Library/Application Support/MeetingRecorder/
//! .venv/bin/python3` — *outside* the .app bundle. macOS 14+ TCC keys
//! permission grants by the calling process's code-signing identity,
//! not by the parent process. So when Python calls EventKit from
//! pyobjc, TCC doesn't attribute the call to
//! `com.joshuarodriguez.meeting-recorder` (the .app's bundle ID); it
//! sees Python as a separate identity with no usage description, no
//! grant, no decision recorded. Result: `auth_status=0` (NotDetermined)
//! and zero events, even after the user has explicitly toggled
//! "Full" on for Meeting Recorder in System Settings.
//!
//! The Rust binary at `Meeting Recorder.app/Contents/MacOS/
//! meeting-recorder` *is* part of the bundle. EventKit calls from
//! here attribute correctly to `com.joshuarodriguez.meeting-recorder`
//! and the existing grant applies.
//!
//! The bridge is one-way: Rust pulls events on a timer and writes
//! them to a JSON sidecar that Python reads in
//! `_calendar_eventkit.py::_load_from_rust_cache()`. Python keeps
//! exposing `/calendar/upcoming` and the rest of the API surface
//! unchanged; only the data source moves.
//!
//! Threading: every EventKit call holds onto an `EKEventStore` whose
//! methods must be invoked from the same retain pool. We do all the
//! work inside one Tokio-free `std::thread` running an autoreleasepool
//! per iteration.

#![cfg(target_os = "macos")]

use std::path::PathBuf;
use std::sync::Arc;
use std::thread;
use std::time::Duration;

use block2::RcBlock;
use objc2::rc::{autoreleasepool, Retained};
use objc2::runtime::{Bool, NSObjectProtocol};
use objc2::sel;
use objc2_event_kit::{
    EKAuthorizationStatus, EKEntityType, EKEvent, EKEventStore,
};
use objc2_foundation::{NSArray, NSDate, NSError};
use serde::Serialize;

use crate::answer::Answer;

const CACHE_FILENAME: &str = "calendar_cache.json";
const POLL_INTERVAL_SECS: u64 = 300; // 5 minutes
const FETCH_HOURS: i64 = 168; // 7 days, matches Python default

/// One serialized meeting. Field names match what
/// `_calendar_eventkit.py::_serialize_event()` returns so Python
/// doesn't need a translation layer.
#[derive(Serialize, Clone, Debug)]
pub struct CalendarEvent {
    pub subject: String,
    pub start: String,    // ISO-8601 local datetime, naive (no tz suffix)
    pub end: String,
    pub location: String,
    pub organizer: String,
    pub attendees: Vec<String>,
    pub duration: i64, // minutes
}

/// What we serialize to the JSON sidecar. The wrapper carries a
/// `generated_at` timestamp so Python can detect a stale cache and
/// flag it in the UI if needed.
#[derive(Serialize)]
struct CalendarCache {
    generated_at: String,
    auth_status: i64,
    fetch_horizon_hours: i64,
    events: Vec<CalendarEvent>,
}

/// Resolve the cache file path. Mirrors backend/config/settings.py's
/// `_user_data_dir()` for macOS.
fn cache_path() -> PathBuf {
    let mut p = dirs::home_dir().expect("no home dir");
    p.push("Library");
    p.push("Application Support");
    p.push("MeetingRecorder");
    p.push(CACHE_FILENAME);
    p
}

/// Public entrypoint: spawn the calendar polling thread. Called from
/// `lib.rs::run()` at app startup. No-op on platforms other than
/// macOS (the whole module is cfg-gated).
pub fn spawn_polling_thread() {
    thread::spawn(|| polling_loop());
}

fn polling_loop() {
    // Block briefly so the rest of app startup logs first; not
    // required, just keeps the launch trace readable.
    thread::sleep(Duration::from_secs(1));

    // objc2-event-kit 0.3.2 marks `EKEventStore::new` unsafe (it allocates
    // a system-wide store; misuse can violate EventKit's threading model).
    // We only call it from this single polling thread, so the safety
    // contract is met.
    let store = unsafe { EKEventStore::new() };
    let store = Arc::new(store);

    // Fire the permission prompt. macOS shows it against the
    // .app bundle (which has the NSCalendarsFullAccessUsageDescription
    // string), the user clicks Allow, the grant is recorded for
    // com.joshuarodriguez.meeting-recorder, and every subsequent
    // EventKit call from this binary picks it up.
    if !autoreleasepool(|_| request_access_blocking(&store)) {
        log::warn!(
            "calendar_macos: full-access request returned false; \
             writing empty cache and giving up. User can re-enable \
             in System Settings → Privacy & Security → Calendars."
        );
        // EKAuthorizationStatus's inner `.0` is isize on this binding;
        // cast to i64 to match what we serialize into the JSON cache.
        write_empty_cache(EKAuthorizationStatus::Denied.0 as i64);
        return;
    }

    log::info!("calendar_macos: full access granted; polling every {}s",
               POLL_INTERVAL_SECS);

    // Steady-state poll loop. Each iteration reads events for the
    // next FETCH_HOURS, writes the cache, sleeps. If the user
    // revokes access mid-session, calendarsForEntityType will start
    // returning empty and we'll write empty caches — Python falls
    // back to whatever it had cached too.
    loop {
        // This thread never returns to a run loop, so nothing else would
        // ever free what EventKit autoreleases: a week of events, every
        // five minutes, for as long as the app is open.
        autoreleasepool(|_| {
            let events = fetch_events(&store, FETCH_HOURS);
            write_cache(events, access_status().0 as i64);
        });
        thread::sleep(Duration::from_secs(POLL_INTERVAL_SECS));
    }
}

fn access_status() -> EKAuthorizationStatus {
    unsafe {
        EKEventStore::authorizationStatusForEntityType(EKEntityType::Event)
    }
}

/// Ask for calendar access and wait for the user's decision, however
/// long they take: this thread has nothing else to do, and giving up
/// left the calendar empty until the app was restarted.
fn request_access_blocking(store: &EKEventStore) -> bool {
    let answer = Arc::new(Answer::new());
    let before = access_status();

    let answer_cb = answer.clone();
    let block = RcBlock::new(move |granted: Bool, error: *mut NSError| {
        if !error.is_null() {
            // Best-effort: log the error description.
            let err: &NSError = unsafe { &*error };
            log::warn!(
                "calendar_macos: access request error: {}",
                err.localizedDescription());
        }
        answer_cb.give(granted.as_bool());
    });

    unsafe {
        // The binding wants `*mut Block<...>` (objc2-event-kit 0.3.2).
        // RcBlock derefs to `&Block<...>` but Rust won't auto-coerce a
        // shared reference to a raw mut pointer, so we cast explicitly.
        // Safe because the completion handler doesn't mutate the block.
        let block_ptr = &*block as *const _ as *mut _;
        // macOS 14 split calendar access into full and write-only and
        // added this method. The app also supports 12 and 13, where
        // sending it is an unknown-selector exception that ends the app.
        if store.respondsToSelector(
            sel!(requestFullAccessToEventsWithCompletion:))
        {
            store.requestFullAccessToEventsWithCompletion(block_ptr);
        } else {
            #[allow(deprecated)]
            store.requestAccessToEntityType_completion(
                EKEntityType::Event, block_ptr);
        }
    }

    let mut waited = false;
    loop {
        if let Some(granted) = answer.wait(Duration::from_secs(60)) {
            return granted;
        }
        // No callback yet. The dialog may still be open, or the choice
        // may have been made in System Settings instead.
        match access_status() {
            EKAuthorizationStatus::FullAccess => return true,
            EKAuthorizationStatus::Denied
            | EKAuthorizationStatus::Restricted => return false,
            // "Add Events Only", chosen since we asked. Where it was that
            // before, the dialog asking for more is still open.
            EKAuthorizationStatus::WriteOnly
                if before != EKAuthorizationStatus::WriteOnly =>
            {
                return false
            }
            _ => {}
        }
        if !waited {
            waited = true;
            log::info!("calendar_macos: still waiting for the calendar \
                        permission to be answered");
        }
    }
}

/// Read events in `[now, now + hours)`. Returns an empty Vec on any
/// EventKit failure; the auth_status check in the polling loop
/// distinguishes "no events" from "lost access".
fn fetch_events(store: &EKEventStore, hours: i64) -> Vec<CalendarEvent> {
    use chrono::Local;

    let now = Local::now();
    let end = now + chrono::Duration::hours(hours);

    let ns_start = NSDate::dateWithTimeIntervalSince1970(
        now.timestamp() as f64);
    let ns_end = NSDate::dateWithTimeIntervalSince1970(
        end.timestamp() as f64);

    // Pass nil for calendars → "all calendars the app can see". On
    // macOS 14+ this also picks up subscribed/iCloud/Exchange
    // calendars the user has enabled in Calendar.app.
    let predicate = unsafe {
        store.predicateForEventsWithStartDate_endDate_calendars(
            &ns_start, &ns_end, None,
        )
    };
    let events: Retained<NSArray<EKEvent>> =
        unsafe { store.eventsMatchingPredicate(&predicate) };

    let mut out: Vec<CalendarEvent> = Vec::with_capacity(events.len());
    for ek in events.iter() {
        if let Some(serialized) = serialize(&ek) {
            out.push(serialized);
        }
    }
    out.sort_by(|a, b| a.start.cmp(&b.start));
    out
}

fn serialize(ek: &EKEvent) -> Option<CalendarEvent> {
    use chrono::{DateTime, Local, TimeZone};

    // objc2-event-kit 0.3 returns these as Retained<…> directly rather
    // than Option<Retained<…>>, so we use them without ? / .map(). If
    // the runtime ever returns nil here, Retained's Deref will trip —
    // hasn't been observed in practice for these methods.
    let title = unsafe { ek.title() }.to_string();
    let start_ns = unsafe { ek.startDate() };
    let end_ns = unsafe { ek.endDate() };
    let start_ts = start_ns.timeIntervalSince1970();
    let end_ts = end_ns.timeIntervalSince1970();

    let start_dt: DateTime<Local> = Local
        .timestamp_opt(start_ts as i64, 0)
        .single()?;
    let end_dt: DateTime<Local> = Local
        .timestamp_opt(end_ts as i64, 0)
        .single()?;
    // Format without tz suffix to match Python's naive-local format.
    let start = start_dt.format("%Y-%m-%dT%H:%M:%S").to_string();
    let end = end_dt.format("%Y-%m-%dT%H:%M:%S").to_string();
    let duration = ((end_ts - start_ts) / 60.0).max(1.0) as i64;

    // location/organizer ARE optional in this binding (Apple docs say
    // both can be nil for events without a location or implicit
    // organizer).
    let location = unsafe { ek.location() }
        .map(|s| s.to_string())
        .unwrap_or_default();
    let organizer = unsafe { ek.organizer() }
        .map(|p| unsafe { p.name() }
            .map(|s| s.to_string())
            .unwrap_or_default())
        .unwrap_or_default();

    let attendees: Vec<String> = unsafe { ek.attendees() }
        .map(|arr| {
            arr.iter()
                .filter_map(|p| {
                    // p.URL() is Retained<NSURL> non-optional in this
                    // binding, but NSURL::absoluteString() returns
                    // Option<Retained<NSString>>. p.name() is also
                    // Option. Prefer email (mailto:foo@bar) — Python
                    // does the same so client-matching code keys on
                    // the same value across platforms. Fall back to
                    // p.name() if either the URL has no absoluteString
                    // or it isn't a mailto: link.
                    let url = unsafe { p.URL() };
                    if let Some(raw) = url.absoluteString()
                        .map(|s| s.to_string())
                    {
                        if let Some(rest) = raw.strip_prefix("mailto:")
                            .or_else(|| raw.strip_prefix("MAILTO:")) {
                            return Some(rest.to_string());
                        }
                    }
                    unsafe { p.name() }.map(|s| s.to_string())
                })
                .collect()
        })
        .unwrap_or_default();

    let title = if title.is_empty() {
        "Untitled Meeting".to_string()
    } else {
        title
    };

    Some(CalendarEvent {
        subject: title,
        start,
        end,
        location,
        organizer,
        attendees,
        duration,
    })
}

fn write_cache(events: Vec<CalendarEvent>, auth_status: i64) {
    use chrono::Local;
    let cache = CalendarCache {
        generated_at: Local::now().format("%Y-%m-%dT%H:%M:%S").to_string(),
        auth_status,
        fetch_horizon_hours: FETCH_HOURS,
        events,
    };
    let path = cache_path();
    if let Some(parent) = path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    let tmp = path.with_extension("json.tmp");
    match serde_json::to_string_pretty(&cache) {
        Ok(text) => {
            if let Err(e) = std::fs::write(&tmp, text) {
                log::warn!("calendar_macos: write tmp failed: {e}");
                return;
            }
            if let Err(e) = std::fs::rename(&tmp, &path) {
                log::warn!("calendar_macos: rename failed: {e}");
                let _ = std::fs::remove_file(&tmp);
                return;
            }
            log::info!(
                "calendar_macos: wrote {} events to {}",
                cache.events.len(),
                path.display());
        }
        Err(e) => log::warn!("calendar_macos: serialize failed: {e}"),
    }
}

fn write_empty_cache(auth_status: i64) {
    write_cache(Vec::new(), auth_status);
}
