"""
Live speaker splitting for the "them" (loopback) stream.

Field report 2026-08-10 (Zoom notetaker parity): dual-stream live
transcription already gives us "you" vs "them" for free (see the module
docstring on core/live_transcriber.py), but every other participant on
the call lands in the same undifferentiated "them" bucket. Zoom's
notetaker splits far-end audio into "Speaker 1" / "Speaker 2" / etc. in
real time; this module is the live (not post-stop) equivalent.

Design goals, in order:

  1. Testable without speechbrain/torch. The CI venv doesn't have them
     (AGENTS.md), so this module takes an injected `embed_fn` rather
     than importing core.speaker_embeddings directly. Production wiring
     (recording_service.py) supplies a real embed_fn backed by ECAPA;
     tests supply a fake that returns fixed vectors.
  2. Never invent a new speaker off a too-short or merely-ambiguous
     utterance. ECAPA-style embeddings are unreliable under ~1s of
     audio (see core/speaker_embeddings.py's own MIN_TOTAL_SECONDS),
     and a live tracker that creates "Speaker 4" every time someone
     says "yeah" is worse than useless — a wrong-but-stable label reads
     as normal conversation lag; a fresh label every few seconds reads
     as broken software. Field report 2026-08-11 is the case that
     proved it: one continuous speaker on a two-person call came out as
     SPEAKER 1/2/3/4/5/6/7/9. See the long "THE ASYMMETRY THIS MODULE
     NOW ENCODES" note above the threshold constants below — matching
     and CREATING are separate decisions with separate bars now.
  3. Bounded drift. A live meeting has no post-hoc correction pass, so
     we cap the number of distinct speakers this tracker will invent
     (MAX_LIVE_SPEAKERS, or the invite's head-count when it is known).
     Past the cap a new voice is left unlabelled rather than given the
     label of someone it clearly is not.
  4. Say "unknown" rather than guess. Every clip the tracker is not
     confident about (ambiguous similarity, a mixed-speaker chunk, a
     new voice still on probation) comes back as None, which the
     transcript shows as plain "Them". A wrong label on someone's words
     is worse than no label.

Not in scope here: WHERE embeddings come from, or how utterance
boundaries are found. Those are the caller's job — in production, each
call to `assign()` corresponds to one VAD-detected utterance chunk (or
one fixed window, in the fallback path) that live_transcriber.py already
carved out for Whisper. Reusing those same boundaries means no extra
segmentation work is needed here.
"""

from __future__ import annotations

from typing import Callable, List, Optional, Tuple

import numpy as np

from utils.logger import get_logger

logger = get_logger(__name__)

# ── Thresholds ───────────────────────────────────────────────────────
#
# Field report 2026-08-11 (live speaker over-splitting), the reason
# every number below moved:
#
#   A real 2-person call on v2.23.0 produced SPEAKER 1, 2, 3, 4, 5, 6,
#   7 and 9 for ONE continuous speaker — a brand-new identity every few
#   seconds. Before v2.21.0 the same call was labelled a flat "them",
#   which was less informative but never WRONG. Trading a vague label
#   for a confidently incorrect one is a regression, not a trade-off.
#
#   Root cause: the old single SIMILARITY_THRESHOLD of 0.75 did double
#   duty. It decided both "is this the same voice?" AND, by failing,
#   "should a new speaker be born?". On the 0.6-8s VAD-sized clips this
#   tracker actually sees, ECAPA-style embeddings are noisy enough that
#   the SAME voice routinely scores under 0.75 — and every one of those
#   dips minted a new speaker. MIN_UTTERANCE_SECONDS only ever gated
#   whether we REUSED the previous label; it never gated creation.
#
# THE ASYMMETRY THIS MODULE NOW ENCODES — the design principle behind
# every constant here:
#
#   * Merging two people into one label is MILDLY wrong. The transcript
#     still reads as a conversation; a human skims it and moves on.
#   * Splitting one person into nine labels is BADLY wrong. It makes the
#     transcript unusable — no one can follow who said what.
#   * A confidently WRONG NAME ("John Doe" on a female speaker) is
#     the WORST of all. It doesn't just look broken, it actively
#     misleads, and it poisons trust in the whole transcript.
#
#   Therefore: bias hard toward MERGING and toward FEWER identities.
#   When in doubt, reuse an existing label. Never mint an identity, and
#   never attach a real name, off a marginal signal. The post-stop
#   pyannote pass sees the whole recording and remains the authority;
#   this live path is a preview and must be conservative.

# Cosine-similarity cutoff for "this is the same voice as an existing
# live centroid" — i.e. the MERGE bar.
#
# Deliberately LOW (0.55, was 0.75). ECAPA cosine on clean multi-second
# audio puts the same speaker at 0.75-0.95, but that range collapses on
# the short, noisy, single-sentence clips the live path works with —
# same-speaker scores of 0.55-0.70 are routine there, and different
# speakers still land around 0.20-0.50. 0.55 sits in the gap: it soaks
# up same-voice jitter (the over-splitting bug) while still sitting
# above where genuinely different voices score. Per the asymmetry
# above, an occasional over-merge is the cheap failure; over-splitting
# is the expensive one.
MATCH_THRESHOLD = 0.55

# The CREATE bar, and deliberately a SEPARATE, much stricter gate than
# the merge bar. A new speaker is only born when the clip is *clearly*
# nobody we've heard so far — best similarity to EVERY existing centroid
# below this. Between NEW_SPEAKER_THRESHOLD and MATCH_THRESHOLD is the
# "ambiguous" band: those clips are handed to the best-matching existing
# speaker rather than minting an identity on a coin flip. That band is
# exactly where the field report's phantom speakers 2-9 came from.
NEW_SPEAKER_THRESHOLD = 0.40

# Minimum clip length before a new identity may be created at all, and
# before ANY known-profile name may be attached. Both gates must pass;
# duration alone is never enough and similarity alone is never enough.
#
# 2.5s is well above MIN_UTTERANCE_SECONDS on purpose: 1s is the floor
# for "embedding is worth computing", but "confident enough to assert a
# NEW PERSON exists" (or to assert someone's actual NAME) needs a lot
# more evidence than that.
MIN_NEW_SPEAKER_SECONDS = 2.5

# Utterances shorter than this are too short to embed reliably. Below
# this we return the previous speaker unchanged rather than embedding at
# all — see design goal #2 above.
MIN_UTTERANCE_SECONDS = 1.0

# Stickiness margin. When several centroids score within this much of
# the best score, prefer whoever was ALREADY talking. Consecutive
# utterances from one person are the overwhelmingly common case in a
# real call; rapid alternation is not. Without this, a run of
# near-ties ping-pongs the label between two centroids mid-sentence,
# which reads as broken even when no new speakers are created.
STICKY_MARGIN = 0.05

# Cosine cutoff for attaching a KNOWN PROFILE'S REAL NAME in the live
# path. Much stricter than SpeakerProfileService.DEFAULT_MATCH_THRESHOLD
# (0.75), which governs the post-stop path where the pipeline has the
# whole recording to average over and the user gets a confirm/undo step.
#
# Field report 2026-08-11: at 0.75 the live transcript labelled a FEMALE
# speaker "JOHN DOE" — a male colleague whose voiceprint happened
# to be saved. A wrong Speaker NUMBER is recoverable; a wrong NAME is
# actively misleading and undermines trust in everything else on screen.
# Below this bar we fall back to "Speaker N" and never guess a name.
PROFILE_NAME_THRESHOLD = 0.88

# Distinct live speakers this tracker will invent when the invite does
# not say how many people are on the call. Past the cap a clearly new
# voice is left unlabelled ("Them") rather than folded into someone it
# is clearly not. Bounds worst-case drift on a long, noisy call (echoes,
# brief crosstalk, a dog barking near someone's mic).
#
# 6, was 10: ten far-end voices is a webinar, not a meeting, and every
# slot above the real head-count is a slot a phantom speaker can take.
# When the invite IS known, set_max_speakers() replaces this with the
# attendee count (see RecordingService.set_live_roster).
MAX_LIVE_SPEAKERS = 6
# Upper bound for invite-derived caps (set_live_roster) so large all-hands
# invites stay bounded while 10-person meetings keep every speaker seat.
MAX_ROSTER_SPEAKERS = 10

# ── New-speaker probation ────────────────────────────────────────────
#
# One clip used to be enough to create a person: a single >= 2.5 s clip
# scoring under NEW_SPEAKER_THRESHOLD against everyone minted "Speaker
# N" for the rest of the call. System audio has been through the meeting
# app's codec, noise suppression and gain control, and one bad clip (a
# laugh, crosstalk, a video played over screen share) lands under 0.40
# easily. Each of those became a permanent phantom.
#
# A clearly new voice is now a CANDIDATE first. It becomes "Speaker N"
# only when a second clearly-new clip matches the candidate at the
# ordinary MATCH bar, within PROBATION_CLIPS embedded clips. Until then
# its clips are left unlabelled. A real new participant talks more than
# once; a one-off artefact does not.
PROBATION_CLIPS = 12
# Candidates held at once. A fourth replaces the oldest.
MAX_CANDIDATES = 3

# ── Mixed-speaker chunks ─────────────────────────────────────────────
#
# A live chunk ends only after 0.4 s of silence (live_transcriber's
# VAD_TRAILING_SILENCE_S) or at the 8 s ceiling, so a quick
# back-and-forth puts two people in one chunk. Its single embedding is a
# blend of both voices: it matches neither well, and used to create a
# speaker who does not exist and drag whichever centroid learned from it
# toward the other person.
#
# Chunks at least this long are embedded as two halves. Halves that
# disagree (below NEW_SPEAKER_THRESHOLD, i.e. "clearly different
# voices") mark the chunk as mixed: it is left unlabelled and nothing
# learns from it. Halves that agree are averaged, which is also a
# steadier embedding than one pass over the whole chunk.
PURITY_CHECK_SECONDS = 4.0

# Two tracked voices whose CENTROIDS are this similar are one person, and
# are merged. Field report (2026-09): one far-end speaker alternating
# between "Speaker 1" and "Speaker 2" for a whole call.
#
# How that happens with the create bar at 0.40: a centroid is born from
# ONE clip. If that clip was noisy, the same person's next long clip can
# score under 0.40 against it and mint a second identity — and nothing
# ever undid that. From then on their clips split between the two by
# whichever noisy mean is closer, and both centroids keep learning the
# same voice.
#
# That learning is what makes the mistake detectable: two centroids
# trained on one voice converge. A centroid is an average of several
# clips, so it is far less noisy than a single clip — same-person
# centroids settle well above the 0.55 clip MATCH bar, while different
# people's stay down in the 0.2-0.5 range clips show. 0.65 is above
# every "different people" figure this module was tuned on. Merging is
# the cheap failure per the asymmetry above; this bar is still set so
# that it takes a real convergence, not one lucky clip.
CONSOLIDATE_THRESHOLD = 0.65

# Naming a live speaker from the SPEAKER'S averaged voice rather than one
# clip. The per-clip bar (PROFILE_NAME_THRESHOLD, 0.88) exists because a
# single 2-3 s clip is noisy — and it is so strict that, in practice,
# recognised voices stayed "Speaker 2" all call (field report
# 2026-10-01). A centroid averaged over several clips and many seconds is
# far less noisy than any one clip, so once a live speaker has that much
# speech behind it, its centroid is compared to the saved profiles at
# the bar the post-call pass uses for a user-confirmed match, plus a
# margin: the live preview has no confirm step.
CENTROID_NAME_THRESHOLD = 0.80
CENTROID_NAME_MIN_SECONDS = 8.0
CENTROID_NAME_MIN_CLIPS = 3


class LiveSpeakerTracker:
    """Assigns a running "Speaker N" (or known display name) label to
    each utterance of loopback audio, using an injected embedding
    function so the class has zero hard ML dependencies of its own.

    Thread-safety: NOT locked internally. live_transcriber.py only ever
    calls `assign()` from its single worker thread (see that module's
    docstring on why there is exactly one worker) — the same invariant
    that keeps faster-whisper calls serialized also keeps this class's
    mutable centroid state safe without its own lock.
    """

    def __init__(
        self,
        embed_fn: Callable[[np.ndarray, int], Optional[np.ndarray]],
        match_threshold: float = MATCH_THRESHOLD,
        new_speaker_threshold: float = NEW_SPEAKER_THRESHOLD,
        min_utterance_seconds: float = MIN_UTTERANCE_SECONDS,
        min_new_speaker_seconds: float = MIN_NEW_SPEAKER_SECONDS,
        sticky_margin: float = STICKY_MARGIN,
        profile_name_threshold: float = PROFILE_NAME_THRESHOLD,
        max_speakers: int = MAX_LIVE_SPEAKERS,
        consolidate_threshold: float = CONSOLIDATE_THRESHOLD,
        profile_lookup: Optional[
            Callable[[np.ndarray], Optional[Tuple[str, float]]]
        ] = None,
    ):
        # embed_fn(pcm, samplerate) -> L2-normalized embedding, or
        # None/raises on failure (both treated the same: no embedding
        # this round). Production wiring points this at
        # core.speaker_embeddings.embed_utterance; tests point it at a
        # fixed lookup table.
        self._embed_fn = embed_fn
        # Every threshold is injectable so this is retunable from the
        # call site (and from a test) without editing the module — the
        # field report 2026-08-11 numbers are defaults, not gospel.
        self._match_threshold = match_threshold
        self._new_speaker_threshold = new_speaker_threshold
        self._min_utterance_seconds = min_utterance_seconds
        self._min_new_speaker_seconds = min_new_speaker_seconds
        self._sticky_margin = max(0.0, sticky_margin)
        self._profile_name_threshold = profile_name_threshold
        self._max_speakers = max(1, max_speakers)
        self._consolidate_threshold = consolidate_threshold
        # Optional: profile_lookup(embedding) -> (display_name, similarity)
        # or None. Wraps SpeakerProfileService.find_match() so a known
        # voice gets its real name immediately instead of a generic
        # "Speaker N". Checked before the live centroid list on every
        # call that reaches embedding, so a known voice is recognized
        # even on the very first utterance of a meeting.
        self._profile_lookup = profile_lookup

        self._centroids: List[np.ndarray] = []
        self._labels: List[str] = []
        # Running-mean sample counts, parallel to _centroids/_labels.
        self._counts: List[int] = []
        # Seconds of speech behind each centroid, parallel to _counts.
        self._seconds: List[float] = []
        self._last_label: Optional[str] = None
        # Monotonic, so a merge that removes "Speaker 2" can't make the
        # next new voice collide with a surviving "Speaker 3".
        self._next_number = 1
        # (from_label, to_label) renames since the last drain — the
        # transcriber rewrites what's on screen from these.
        self._relabels: List[Tuple[str, str]] = []
        # The cap set at construction, restored by reset() so one
        # meeting's attendee count never carries into the next.
        self._default_max_speakers = self._max_speakers
        # New-speaker candidates on probation: [embedding, seconds, age
        # in embedded clips]. See PROBATION_CLIPS.
        self._candidates: List[list] = []
        self._stats = self._fresh_stats()

    @staticmethod
    def _fresh_stats() -> dict:
        return {
            "clips": 0,
            "matched": 0,
            "created": 0,
            "candidates": 0,
            "candidates_expired": 0,
            "ambiguous": 0,
            "short_new": 0,
            "at_cap": 0,
            "mixed": 0,
            "named": 0,
            "merged": 0,
        }

    def stats(self) -> dict:
        """Counts of every decision since the last reset, plus the cap
        in force and the speakers tracked. Numbers only: this goes to
        events.jsonl, which never carries names."""
        out = dict(self._stats)
        out["speakers"] = len(self._centroids)
        out["max_speakers"] = self._max_speakers
        return out

    def set_max_speakers(self, n: int) -> None:
        """Cap the live speakers for THIS meeting, normally from the
        invite's head-count. Lowering the cap never deletes a speaker
        already shown; it only stops new ones being created."""
        try:
            self._max_speakers = max(1, int(n))
        except (TypeError, ValueError):
            return
        logger.info(f"Live speakers: cap set to {self._max_speakers}")

    def drain_relabels(self) -> List[Tuple[str, str]]:
        """Label renames decided since the last call, oldest first.
        Every segment already shown under ``from`` belongs under ``to``."""
        out, self._relabels = self._relabels, []
        return out

    @property
    def speaker_count(self) -> int:
        """Number of distinct live speakers currently tracked."""
        return len(self._centroids)

    def reset(self) -> None:
        """Clear all state. Called at the start of every new recording
        so "Speaker 1" from last week's meeting doesn't silently carry
        over — a fresh meeting should not inherit generic-labeled
        centroids from a completely different set of people. Known
        SpeakerProfile matches are unaffected since profile_lookup is
        re-consulted fresh on every call regardless of this reset."""
        self._centroids = []
        self._labels = []
        self._counts = []
        self._seconds = []
        self._last_label = None
        self._next_number = 1
        self._relabels = []
        self._max_speakers = self._default_max_speakers
        self._candidates = []
        self._stats = self._fresh_stats()

    def assign(self, pcm: np.ndarray, samplerate: int) -> Optional[str]:
        """Return a speaker label for one utterance of loopback audio,
        or None when the tracker is not confident who it is. None means
        "show it as Them": an honest unknown instead of a confident
        wrong name.

        Never raises — any embedding failure degrades to reusing the
        previous label (or None if there isn't one yet), so a flaky
        embed call can never break the live transcript.
        """
        duration_s = (len(pcm) / float(samplerate)) if (
            pcm is not None and samplerate) else 0.0

        if duration_s < self._min_utterance_seconds:
            # Too short to trust an embedding on — never even call
            # embed_fn. Stick with whoever was talking a moment ago
            # rather than risk inventing a new speaker off a one-word
            # backchannel ("yeah", "mm-hmm"). With nobody heard yet
            # there is nobody to stick with: unlabelled, and no
            # centroid is created from this unreliable sample.
            return self._last_label

        if duration_s >= PURITY_CHECK_SECONDS:
            embedding, mixed = self._embed_halves(pcm, samplerate)
            if mixed:
                # Two voices in one chunk. Neither label is right for
                # all of it, and learning from the blend would pull a
                # centroid toward the other person. See
                # PURITY_CHECK_SECONDS.
                self._stats["mixed"] += 1
                self._age_candidates()
                self._last_label = None
                return None
        else:
            embedding = self._safe_embed(pcm, samplerate)
        if embedding is None:
            # embed_fn failed or returned a degenerate/near-zero vector
            # — fall back to the previous label, if any.
            return self._last_label
        self._stats["clips"] += 1
        self._age_candidates()

        # ── Known-profile naming: two gates, both required ────────────
        #
        # Field report 2026-08-11: a female speaker was labelled "JOHN
        # DOE" live. A wrong name is worse than a wrong number — it
        # reads as a confident assertion about a real person. So a name
        # is only attached when the clip is long enough to be worth
        # trusting AND the similarity clears a bar well above the
        # post-stop one. Anything short of that falls through to the
        # generic "Speaker N" path below rather than guessing.
        #
        # Post-stop diarization (core/diarization.py + the speaker
        # profile confirm flow) sees the WHOLE recording and remains the
        # authority for names; this live path is a preview that has one
        # noisy clip to go on, so it must be conservative.
        if (self._profile_lookup is not None
                and duration_s >= self._min_new_speaker_seconds):
            try:
                match = self._profile_lookup(embedding)
            except Exception as e:
                logger.debug(f"Live speaker profile lookup failed: {e}")
                match = None
            if match is not None:
                name, similarity = match
                try:
                    sim = float(similarity)
                except (TypeError, ValueError):
                    # A lookup that can't tell us how confident it is
                    # gets treated as not confident enough — see the
                    # asymmetry note at the top of this module.
                    sim = -1.0
                if name and sim >= self._profile_name_threshold:
                    # Bind the name to a centroid. Returning it without
                    # one left the same person's SHORT clips — which
                    # never reach this lookup — to be matched against
                    # the generic centroids, so one known voice
                    # alternated between its name and "Speaker N".
                    if self._bind_name(name, embedding):
                        logger.info(
                            f"Live speaker named from one clip at {sim:.3f} "
                            f"({duration_s:.1f}s)")
                        self._stats["named"] += 1
                        self._last_label = name
                        return name
                    logger.info(
                        "Live speaker name withheld: no room under the "
                        f"cap of {self._max_speakers}")
                    self._stats["at_cap"] += 1
                    self._last_label = None
                    return None
                else:
                    logger.debug(
                        f"Live profile match '{name}' at {sim:.3f} is below "
                        f"the live naming bar ({self._profile_name_threshold}); "
                        f"falling back to a generic Speaker label.")

        label = self._match_or_create(embedding, duration_s)
        self._last_label = label
        return label

    # ── internals ────────────────────────────────────────────────────

    def _safe_embed(
        self, pcm: np.ndarray, samplerate: int,
    ) -> Optional[np.ndarray]:
        try:
            raw = self._embed_fn(pcm, samplerate)
        except Exception as e:
            logger.debug(f"Live speaker embed_fn raised: {e}")
            return None
        if raw is None:
            return None
        emb = np.asarray(raw, dtype=np.float32).reshape(-1)
        if not np.all(np.isfinite(emb)):
            return None
        norm = float(np.linalg.norm(emb))
        if not np.isfinite(norm) or norm < 1e-8:
            return None
        return emb / norm

    def _new_label(self) -> str:
        taken = set(self._labels)
        while f"Speaker {self._next_number}" in taken:
            self._next_number += 1
        return f"Speaker {self._next_number}"

    def _is_generic(self, label: str) -> bool:
        return label.startswith("Speaker ")

    def _rename(self, old: str, new: str) -> None:
        if old == new:
            return
        self._relabels.append((old, new))
        if self._last_label == old:
            self._last_label = new

    def _bind_name(self, name: str, embedding: np.ndarray) -> bool:
        """Give a confidently named voice a centroid under its name.
        False when that would need a new centroid past the cap: a name
        is held to the same head-count as a number."""
        if name in self._labels:
            self._update_centroid(self._labels.index(name), embedding)
            self._consolidate()
            return True
        sims = [float(np.dot(embedding, c)) for c in self._centroids]
        best = max(range(len(sims)), key=sims.__getitem__, default=-1)
        if (best >= 0 and sims[best] >= self._match_threshold
                and self._is_generic(self._labels[best])):
            # The generic speaker we've been tracking IS this person.
            self._rename(self._labels[best], name)
            self._labels[best] = name
            self._update_centroid(best, embedding)
            self._consolidate()
            return True
        if len(self._centroids) >= self._max_speakers:
            return False
        self._centroids.append(embedding)
        self._labels.append(name)
        self._counts.append(1)
        self._seconds.append(0.0)
        self._consolidate()
        return True

    def _embed_halves(
        self, pcm: np.ndarray, samplerate: int,
    ) -> Tuple[Optional[np.ndarray], bool]:
        """(embedding, mixed) for a long chunk. The embedding is the
        normalised mean of the two halves; mixed is True when the halves
        sound like two different people. Falls back to one embedding of
        the whole chunk when either half fails to embed."""
        mid = len(pcm) // 2
        first = self._safe_embed(pcm[:mid], samplerate)
        second = self._safe_embed(pcm[mid:], samplerate)
        if first is None or second is None:
            return self._safe_embed(pcm, samplerate), False
        agreement = float(np.dot(first, second))
        if agreement < self._new_speaker_threshold:
            logger.info(
                f"Live chunk unlabelled: halves disagree ({agreement:.3f} < "
                f"{self._new_speaker_threshold}), two voices in one chunk")
            return None, True
        mean = first + second
        norm = float(np.linalg.norm(mean))
        if not np.isfinite(norm) or norm < 1e-8:
            return None, False
        return mean / norm, False

    def _age_candidates(self) -> None:
        kept = []
        for cand in self._candidates:
            cand[2] += 1
            if cand[2] > PROBATION_CLIPS:
                self._stats["candidates_expired"] += 1
                logger.info(
                    "Live speaker candidate expired: never heard again "
                    f"within {PROBATION_CLIPS} clips")
            else:
                kept.append(cand)
        self._candidates = kept

    def _consolidate(self) -> None:
        """Merge centroids that have converged on one voice. The older
        identity survives (it is what the user has been reading), except
        that a real name always outlives a generic number; two different
        names are never merged."""
        merged = True
        while merged:
            merged = False
            n = len(self._centroids)
            for i in range(n):
                for j in range(i + 1, n):
                    sim = float(np.dot(self._centroids[i],
                                       self._centroids[j]))
                    if sim < self._consolidate_threshold:
                        continue
                    a, b = self._labels[i], self._labels[j]
                    if not self._is_generic(a) and not self._is_generic(b):
                        continue
                    keep, drop = (i, j)
                    if self._is_generic(a) and not self._is_generic(b):
                        keep, drop = (j, i)
                    ck, cd = self._counts[keep], self._counts[drop]
                    mean = (self._centroids[keep] * ck
                            + self._centroids[drop] * cd) / (ck + cd)
                    norm = float(np.linalg.norm(mean))
                    if norm > 1e-8:
                        self._centroids[keep] = mean / norm
                    self._counts[keep] = ck + cd
                    self._seconds[keep] += self._seconds[drop]
                    keep_desc = (
                        self._labels[keep]
                        if self._is_generic(self._labels[keep])
                        else "a saved voice"
                    )
                    logger.info(
                        f"Live speakers merged: {self._labels[drop]} → "
                        f"{keep_desc} (centroid similarity "
                        f"{sim:.3f} ≥ {self._consolidate_threshold})")
                    self._stats["merged"] += 1
                    self._rename(self._labels[drop], self._labels[keep])
                    del self._centroids[drop]
                    del self._labels[drop]
                    del self._counts[drop]
                    del self._seconds[drop]
                    merged = True
                    break
                if merged:
                    break

    def _match_or_create(
        self, embedding: np.ndarray, duration_s: float,
    ) -> Optional[str]:
        """Pick a label for one embedded utterance.

        Field report 2026-08-11: the decision order here is the whole
        fix. Creating a speaker is now a strictly harder thing to do
        than matching one — it needs its OWN threshold (much lower, i.e.
        "clearly nobody we know") AND its own duration floor. Every
        other outcome funnels into "assign the best existing match",
        because per the asymmetry at the top of this module, an
        over-merge is a survivable transcript and an over-split is not.
        """
        sims = [float(np.dot(embedding, c)) for c in self._centroids]

        best_idx = -1
        best_sim = -1.0
        for i, sim in enumerate(sims):
            if sim > best_sim:
                best_idx, best_sim = i, sim

        raw_best_sim = best_sim

        # Stickiness: among candidates that already clear the match bar
        # and are within STICKY_MARGIN of the best score, prefer whoever
        # was already talking. Real calls are runs of consecutive turns,
        # not per-sentence alternation, so a near-tie should resolve
        # toward continuity rather than flipping the label mid-thought.
        # Restricting stickiness to scores >= _match_threshold prevents
        # lowering best_sim below _match_threshold (dropping a valid
        # match) or below _new_speaker_threshold (spawning a phantom).
        if (self._last_label is not None and best_idx >= 0
                and best_sim >= self._match_threshold):
            for i, sim in enumerate(sims):
                if (self._labels[i] == self._last_label
                        and sim >= self._match_threshold
                        and sim >= best_sim - self._sticky_margin):
                    best_idx, best_sim = i, sim
                    break

        if best_idx >= 0 and best_sim >= self._match_threshold:
            # Same voice as someone we're already tracking. The common,
            # boring, correct case — and now MUCH easier to reach than
            # it was at 0.75.
            label = self._labels[best_idx]
            self._update_centroid(best_idx, embedding)
            self._seconds[best_idx] += duration_s
            self._stats["matched"] += 1
            self._name_from_centroid(best_idx)
            # Learning may have pulled this centroid onto another one
            # that is the same person; if so the label may have changed.
            self._consolidate()
            return label if label in self._labels else self._resolve(label)

        # "Clearly different" means below the (much lower) create bar
        # against EVERY existing centroid. best_idx < 0 means there are
        # no centroids at all yet, which is trivially "clearly
        # different" — the first real speaker of the meeting.
        clearly_different = (best_idx < 0) or (
            raw_best_sim < self._new_speaker_threshold)

        if not clearly_different:
            # The ambiguous band (between the create and match bars):
            # the exact band that produced speakers 2-9 in the
            # 2026-08-11 field report. This used to hand out the
            # nearest speaker's label, which is how one person's words
            # appeared under another's name. Unlabelled now: nothing is
            # created, nothing learns, and the screen says "Them"
            # instead of asserting someone it may not be.
            self._stats["ambiguous"] += 1
            logger.info(
                f"Live clip unlabelled: ambiguous (best {best_sim:.3f} "
                f"between {self._new_speaker_threshold} and "
                f"{self._match_threshold}, {duration_s:.1f}s)")
            return None

        if duration_s < self._min_new_speaker_seconds:
            # Clearly nobody we know, but too short to found anyone on.
            self._stats["short_new"] += 1
            return None

        if len(self._centroids) >= self._max_speakers:
            # Every seat the invite accounts for is taken. A clearly
            # different voice is not one of those people, so it is not
            # given one of their labels either.
            self._stats["at_cap"] += 1
            logger.info(
                f"Live clip unlabelled: new voice at the cap of "
                f"{self._max_speakers} speakers")
            return None

        return self._probation(embedding, duration_s, best_sim)

    def _probation(
        self, embedding: np.ndarray, duration_s: float, best_sim: float,
    ) -> Optional[str]:
        """A clearly new voice. Promote the candidate it confirms, or
        hold it as a candidate. See PROBATION_CLIPS."""
        cand_sims = [float(np.dot(embedding, c[0])) for c in self._candidates]
        best_c = max(range(len(cand_sims)), key=cand_sims.__getitem__,
                     default=-1)
        if best_c >= 0 and cand_sims[best_c] >= self._match_threshold:
            cand = self._candidates.pop(best_c)
            mean = cand[0] + embedding
            norm = float(np.linalg.norm(mean))
            centroid = mean / norm if norm > 1e-8 else embedding
            label = self._new_label()
            self._next_number += 1
            self._centroids.append(centroid)
            self._labels.append(label)
            self._counts.append(2)
            self._seconds.append(cand[1] + duration_s)
            self._stats["created"] += 1
            logger.info(
                f"Live speaker created: {label} (second clip confirms the "
                f"candidate at {cand_sims[best_c]:.3f}; best existing "
                f"{best_sim:.3f} < {self._new_speaker_threshold}; "
                f"{len(self._centroids)}/{self._max_speakers} speakers)")
            return label
        self._candidates.append([embedding, duration_s, 0])
        if len(self._candidates) > MAX_CANDIDATES:
            self._candidates.pop(0)
        self._stats["candidates"] += 1
        logger.info(
            f"Live speaker candidate held (best existing {best_sim:.3f}, "
            f"{duration_s:.1f}s); needs a second matching clip")
        return None

    def _name_from_centroid(self, idx: int) -> None:
        """Give a generic live speaker a saved profile's name once there
        is enough of their voice to trust the average. See
        CENTROID_NAME_THRESHOLD. A name already on another live speaker
        means the two are one person — the rename makes _consolidate
        merge them."""
        if self._profile_lookup is None:
            return
        label = self._labels[idx]
        if not self._is_generic(label):
            return
        if (self._seconds[idx] < CENTROID_NAME_MIN_SECONDS
                or self._counts[idx] < CENTROID_NAME_MIN_CLIPS):
            return
        try:
            match = self._profile_lookup(self._centroids[idx])
        except Exception as e:  # noqa: BLE001
            logger.debug(f"Live centroid profile lookup failed: {e}")
            return
        if not match:
            return
        name, similarity = match
        try:
            sim = float(similarity)
        except (TypeError, ValueError):
            return
        if not name or sim < CENTROID_NAME_THRESHOLD:
            return
        logger.info(f"Live speaker {label} recognised as a saved voice "
                    f"(centroid similarity {sim:.3f}, "
                    f"{self._seconds[idx]:.0f}s of speech)")
        self._stats["named"] += 1
        self._rename(label, name)
        self._labels[idx] = name
        if self._labels.count(name) > 1:
            self._merge_same_name(name)

    def _merge_same_name(self, name: str) -> None:
        idxs = [i for i, lab in enumerate(self._labels) if lab == name]
        keep = idxs[0]
        for drop in reversed(idxs[1:]):
            ck, cd = self._counts[keep], self._counts[drop]
            mean = (self._centroids[keep] * ck
                    + self._centroids[drop] * cd) / (ck + cd)
            norm = float(np.linalg.norm(mean))
            if norm > 1e-8:
                self._centroids[keep] = mean / norm
            self._counts[keep] = ck + cd
            self._seconds[keep] += self._seconds[drop]
            del self._centroids[drop]
            del self._labels[drop]
            del self._counts[drop]
            del self._seconds[drop]

    def _resolve(self, label: str) -> str:
        """Where a label went after the renames recorded so far."""
        for old, new in self._relabels:
            if old == label:
                label = new
        return label

    def _update_centroid(self, idx: int, embedding: np.ndarray) -> None:
        """Running-mean update of centroid `idx` with a new sample,
        re-normalized so cosine comparisons stay meaningful."""
        n = self._counts[idx]
        updated = (self._centroids[idx] * n + embedding) / (n + 1)
        norm = float(np.linalg.norm(updated))
        if norm > 1e-8:
            self._centroids[idx] = updated / norm
        self._counts[idx] = n + 1
