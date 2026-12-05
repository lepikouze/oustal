# Hello — changelog

## 1.2.0
- Needs core API 1.1 (lot 1 of Oustal).
- A greeting can be planned for a day and a time (third migration) and ticked off from Today.
- Today: card with tick boxes, summary line, progress, "Next at", a glance tile, "Needs you" when a greeting is late.
- Reminder at the planned time, morning summary contribution, "Pick up where you left off" when a greeting is opened.
- Palette command in French and English: "mot appeler mamie demain 15h" / "greeting call grandma tomorrow 3pm".

## 1.1.0
- Each greeting has a mood (second migration, written in Python: `0002_mood.py`).
- The Today card shows the mood.

## 1.0.0
- First version: greetings stored in the app's own database, page, Today card, AI actions, search, badge.
