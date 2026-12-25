//! One yes-or-no answer, given on another thread.
//!
//! For macOS permission requests, whose answer arrives in a callback on
//! a queue of the system's choosing: possibly before the caller has
//! begun to wait, and possibly never.
#![cfg_attr(not(target_os = "macos"), allow(dead_code))]

use std::sync::{Condvar, Mutex};
use std::time::Duration;

pub struct Answer {
    value: Mutex<Option<bool>>,
    given: Condvar,
}

impl Answer {
    pub const fn new() -> Self {
        Self { value: Mutex::new(None), given: Condvar::new() }
    }

    pub fn give(&self, value: bool) {
        *self.value.lock().unwrap_or_else(|p| p.into_inner()) = Some(value);
        self.given.notify_all();
    }

    /// The answer, waiting up to `timeout` for it. None if there is none
    /// yet; it can be asked for again.
    ///
    /// The value is what is waited on, not the notification: a bare
    /// `wait_timeout` misses a notification sent before it began, and
    /// may return for no reason at all.
    pub fn wait(&self, timeout: Duration) -> Option<bool> {
        let value = self.value.lock().unwrap_or_else(|p| p.into_inner());
        let (value, _) = self
            .given
            .wait_timeout_while(value, timeout, |v| v.is_none())
            .unwrap_or_else(|p| p.into_inner());
        *value
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::Arc;
    use std::time::Instant;

    #[test]
    fn an_answer_given_before_the_wait_is_not_missed() {
        let a = Answer::new();
        a.give(true);
        let began = Instant::now();
        assert_eq!(a.wait(Duration::from_secs(30)), Some(true));
        assert!(began.elapsed() < Duration::from_secs(5));
    }

    #[test]
    fn a_wake_up_without_an_answer_is_not_a_no() {
        let a = Arc::new(Answer::new());
        let other = a.clone();
        let t = std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(50));
            other.given.notify_all();
            std::thread::sleep(Duration::from_millis(50));
            other.give(true);
        });
        assert_eq!(a.wait(Duration::from_secs(30)), Some(true));
        t.join().unwrap();
    }

    #[test]
    fn no_answer_yet_can_be_asked_again() {
        let a = Answer::new();
        assert_eq!(a.wait(Duration::from_millis(20)), None);
        a.give(false);
        assert_eq!(a.wait(Duration::from_millis(20)), Some(false));
    }
}
