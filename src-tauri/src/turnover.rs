//! Who may replace the backend process, and when it was last replaced.
//!
//! Three parties start or stop the Python backend: the watchdog thread,
//! the `restart_backend` command, and closing the window. The watchdog
//! looks at the process, spends up to seconds probing it, and only then
//! acts, so its decision can be about a process that is already gone:
//!   * a restart takes the old process away; the watchdog sees "no
//!     process, port free" and starts one too, and there are two;
//!   * the watchdog has counted the old process as unresponsive long
//!     enough to kill, and kills the one that just replaced it;
//!   * the window closes, the backend is killed, and the watchdog starts
//!     another in the moments before the app exits.
//!
//! So replacing the backend is done holding a claim, and a claim made
//! for a decision is refused when the process it was about is not the
//! current one any more.

use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Mutex, MutexGuard, TryLockError};
use std::time::{Duration, Instant};

pub struct Turnover {
    claim: Mutex<()>,
    started: AtomicU64,
    started_at: Mutex<Option<Instant>>,
    closing: AtomicBool,
}

impl Turnover {
    pub const fn new() -> Self {
        Self {
            claim: Mutex::new(()),
            started: AtomicU64::new(0),
            started_at: Mutex::new(None),
            closing: AtomicBool::new(false),
        }
    }

    /// Names the backend running now, for `claim_for`.
    pub fn current(&self) -> u64 {
        self.started.load(Ordering::SeqCst)
    }

    /// The right to replace the backend, waiting for whoever has it.
    /// None once the app is closing.
    pub fn claim(&self) -> Option<MutexGuard<'_, ()>> {
        let guard = self.claim.lock().unwrap_or_else(|p| p.into_inner());
        (!self.is_closing()).then_some(guard)
    }

    /// The right to act on a decision made about backend `seen`. None
    /// when somebody is replacing it right now, or already has.
    pub fn claim_for(&self, seen: u64) -> Option<MutexGuard<'_, ()>> {
        let guard = match self.claim.try_lock() {
            Ok(guard) => guard,
            Err(TryLockError::Poisoned(p)) => p.into_inner(),
            Err(TryLockError::WouldBlock) => return None,
        };
        (!self.is_closing() && self.current() == seen).then_some(guard)
    }

    /// A new backend has been started.
    pub fn record_start(&self) {
        if let Ok(mut at) = self.started_at.lock() {
            *at = Some(Instant::now());
        }
        self.started.fetch_add(1, Ordering::SeqCst);
    }

    /// How long ago the running backend was started. Forever, if none
    /// ever was.
    pub fn since_start(&self) -> Duration {
        self.started_at
            .lock()
            .ok()
            .and_then(|at| at.map(|t| t.elapsed()))
            .unwrap_or(Duration::MAX)
    }

    /// The app is going away: nothing may start a backend from here on.
    pub fn close(&self) {
        self.closing.store(true, Ordering::SeqCst);
    }

    pub fn is_closing(&self) -> bool {
        self.closing.load(Ordering::SeqCst)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_decision_about_the_running_backend_may_be_acted_on() {
        let t = Turnover::new();
        t.record_start();
        assert!(t.claim_for(t.current()).is_some());
    }

    #[test]
    fn a_decision_about_a_replaced_backend_is_refused() {
        let t = Turnover::new();
        t.record_start();
        let seen = t.current();
        {
            let _restart = t.claim().unwrap();
            t.record_start();
        }
        assert!(t.claim_for(seen).is_none());
    }

    #[test]
    fn the_watchdog_does_not_act_beside_a_restart() {
        let t = Turnover::new();
        t.record_start();
        let _restart = t.claim().unwrap();
        assert!(t.claim_for(t.current()).is_none());
    }

    #[test]
    fn nothing_starts_a_backend_once_the_app_is_closing() {
        let t = Turnover::new();
        t.record_start();
        t.close();
        assert!(t.claim().is_none());
        assert!(t.claim_for(t.current()).is_none());
    }

    #[test]
    fn a_claim_survives_a_holder_that_panicked() {
        let t = Turnover::new();
        let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            let _guard = t.claim().unwrap();
            panic!("simulated");
        }));
        assert!(t.claim_for(t.current()).is_some());
        assert!(t.claim().is_some());
    }

    #[test]
    fn a_backend_that_never_started_is_not_a_recent_one() {
        let t = Turnover::new();
        assert_eq!(t.since_start(), Duration::MAX);
        t.record_start();
        assert!(t.since_start() < Duration::from_secs(5));
    }
}
