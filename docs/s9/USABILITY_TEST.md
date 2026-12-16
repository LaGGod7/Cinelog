# NFR-08 usability test (UT-01): log a film, 10 people

**Target (S1):** a new user logs a film with median <= 30 s and <= 3 clicks, without training; usable at 360 px.

## Already checked by script (build environment)

* `python -m scripts.log_flow_check http://localhost:8000`: the flow takes **3 clicks** on a 360 px phone and on a
  1366 px laptop (open the "Log it" bar, choose the stars, "Post to diary"; the film is picked by typing and pressing
  Enter). Before this sprint it took 4: the search list could only be clicked. Arrow keys and Enter now work in every film
  search (`FilmSearch` in `frontend/src/ui.jsx`). Log: `backend/logs/log_flow_check.txt`.
* Every page at 360 px: no content runs off the screen (`backend/logs/mobile_360_check.txt`). The tab bars on Club,
  Moderation and Admin used to push Watchlist, Members, Desk stats, Audit log and Mailbox off a phone screen with no way to
  reach them; they now scroll sideways (`.seg` in `frontend/src/styles.css`).

## The timed test with people (to do: Omkar runs it, everyone brings 2-3 people)

**Who:** 10 people who have never used CineLog (classmates from other teams, family). Mix phone and laptop (at least 4
on a phone).

**Setup:** site running with the demo data; each person gets a fresh account made beforehand (so sign-up is not timed);
signed in, on the Home page. Screen recording on (phone: built-in recorder; laptop: Win+Alt+R).

**Say only this:** "You watched *Inception* yesterday and you'd give it four stars. Please add that to your diary.
Think aloud if you like. I can't help you." Start the stopwatch when they touch the screen, stop when the
"Added to your diary" message appears. Count every click / tap.

**Record:**

| # | Device | Time (s) | Clicks | Finished without help? | Where they hesitated |
|---|---|---|---|---|---|
| 1 | | | | | |
| 2 | | | | | |
| 3 | | | | | |
| 4 | | | | | |
| 5 | | | | | |
| 6 | | | | | |
| 7 | | | | | |
| 8 | | | | | |
| 9 | | | | | |
| 10 | | | | | |
| **median** | | | | | |

"Yesterday" is part of the task on purpose: it costs one extra tap ("Yesterday" button), so the honest click budget for
this exact task is 4; report both the median clicks and how many people needed more than 4.

**After the task, two questions** (1 = strongly disagree, 5 = strongly agree):
1. "It was easy to log the film." 2. "I would know how to do it again without help."

**Pass:** median time <= 30 s, median clicks <= 3 for the plain task (or <= 4 with "Yesterday"), at least 8 of 10 finish
without help. Put the filled table, the recordings' file names and any changes it leads to in the S7 test register (UT-01)
and the traceability matrix (NFR08 row).
