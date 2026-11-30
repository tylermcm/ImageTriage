# Plan: pause and resume a cull analysis

Status: planned, not built.

## Goal

A long analysis (about 20 minutes for 2,400 photos with ranking and the eyes check) can be paused and resumed, even after the app is closed, without redoing finished work. Today the only choices mid-run are to let it finish or cancel.

## What a cancel keeps today

| Stage | Where | Kept on cancel? |
|---|---|---|
| Capture times and brackets | `CascadeRunTask._read_frames` | No, but it is cheap (metadata only). |
| Reading previews and measuring sharpness and clipping | `extract_features` + `FeatureCache` (`cascade_features.json`) | **Yes.** The cache is saved on cancel. |
| Eyes-closed check | `CascadeRunTask._check_blinks` + `BlinkScoreCache` (`cascade_blink.json`) | **No.** `scorers.blink(missing)` scores the whole folder in one call and saves only after it returns. |
| AI ranking (MANIQA and aesthetic) | `pipeline.run_cascade`, called per stack through `_Recording` in `task.py` | **No.** There is no cache: every run ranks from scratch. This is the slowest part. |
| Faces for People | `_index_people` + `FaceCache` | **Yes.** It works in batches and saves in `finally`. |
| Deciding, writing the report | `run_folder`, `write_export`, `write_ledger` | Cheap: runs again. |

The approach: make every slow stage keep its progress on disk. "Resume" is then just a new run that finds most of the work already done. No in-memory run state has to be frozen.

## Steps

### 1. Eyes check in batches (`cascade/task.py`)

- In `_check_blinks`, score `missing` in batches (reuse `FACES_BATCH`, or a `BLINK_BATCH` of about 16). Call `self._check_cancelled()` between batches, and `cache.put` each score as it comes back.
- Save the cache after each batch (or at most every few seconds), and in a `finally` so a cancel keeps what was scored.
- A `RankerCancelled` mid-batch loses only that batch.

### 2. Ranker score cache (new `cascade/score_cache.py`, used in `task.py`)

- Add a `RankerScoreCache`, modeled on `BlinkScoreCache`: keyed by path plus file signature (size and mtime), with a model id per ranker so new weights invalidate old scores. Store it in `paths.artifacts_dir / "cascade_rank_scores.json"`.
- Add a `_Cached` scorer wrapper beside `_Recording`. It answers keys already in the cache, sends only the missing ones to the worker, and stores and saves the new scores (throttled, plus a final save in `run`'s `finally`).
- Wrap order: `_Recording(_Cached(scorer))`, so the report still records every score used.
- Scores don't depend on threshold settings, so they stay valid if the user changes sliders between pause and resume.
- Check: does the ranker give the same score on CPU and GPU? If not exactly, it's still fine to reuse, but note it in the cache docstring.

### 3. Pause in the run (`cascade/task.py`, `qml_shell/cull_real.py`)

- Add `pause()` beside `cancel()`. It sets the same flag plus `_pause_requested`, so the run stops exactly the way a cancel does (rankers are killed, caches saved).
- Add a `paused = Signal(str, str)` (folder, progress text) to `CascadeRunSignals`, emitted instead of `cancelled` when a pause was asked for.
- Record how far the run got (the stage, and done/total of that stage) so the window can say "Paused during ranking: 1,200 of 2,367".

### 4. The Cull window (`qml_shell/cull_model.py`, `qml/CullWindow.qml`)

- **Run page:** add a **Pause** button beside "Cancel analysis" (line ~488 in `CullWindow.qml`). Add a `pauseRun` slot next to `cancelRun` (`cull_model.py` ~2106).
- **New `paused` state:** the run page shows the stage list frozen with "Paused" and the progress text, plus three buttons:
  - **Resume:** calls `_start_real()` with the settings saved at pause time, or the current ones if the user changed sliders.
  - **Discard:** clears the paused state and returns to Prepare. It does not delete caches (they're shared with other features and harmless).
  - **Close:** keeps the paused state.
- **Cancel** stays as it is: it ends the run and returns to Prepare. The caches it kept still speed up the next run, which is fine.
- "Keep browsing" (hide) still works while running. A paused run shows in whatever indicator the hidden run uses now.

### 5. Remember a paused folder (new `qml_shell/cull_pause_store.py`)

- Write `cull_paused.json` to the folder's `artifacts_dir`, like the review state in `cull_review_store.py`. It holds the settings (`vals`, `adv`, rank, eyes), the stage, done/total, and the time.
- When the Cull window opens on a folder that has the file, start on the paused page instead of Prepare.
- Delete the file when the run finishes, or on Discard or Cancel.
- If the file's settings refer to rankers that are no longer installed, resume without them and say so (the run already reports "Ranking skipped").

### 6. Native cull path (`qml_shell/cull_native.py`, `NativeCullRun`)

- Check whether the native engine caches per-photo work. If it can't resume, hide Pause in native mode. Don't offer a Pause that silently starts over.

## Tests

- `tests/test_cascade_task_*` (or a new `tests/test_cascade_pause.py`), with fake scorers that count calls:
  - Pause during the eyes check, then resume: every photo is scored exactly once in total.
  - Pause during ranking, then resume: stacks already ranked are not sent to the ranker again.
  - A paused-then-resumed run writes the same report as an uninterrupted run.
  - Changing a threshold between pause and resume: the scores are reused and the decisions follow the new threshold.
- `tests/test_qml_shell_cull.py`: Pause shows the paused page; Resume restarts; Discard returns to Prepare and removes `cull_paused.json`; reopening the window on a paused folder shows the paused page.
- The existing cull suites still pass: `test_qml_shell_cull.py`, `test_cull_all_settings.py`, `test_qml_cull_honesty.py`, `test_qml_shell_cull_real.py`, `test_qml_cull_review.py`, `test_native_cull_profile_ui.py`.
- Run `graphify update .` after the changes.

## Open questions

- Should Cancel also keep the paused state (making Pause and Cancel the same thing)? The plan keeps them separate: Pause means "come back", Cancel means "start fresh next time".
- Should closing the app during a run pause it automatically? This is cheap once steps 1 to 5 exist. Have `close()` call `pauseRun` instead of cancel.
