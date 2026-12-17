# Punch Clock (Sprocket)

A clock-in, clock-out tracker for Windows with a mascot. Sprocket is a one-eyed blob who watches which app is in front and comments on it.

Single file, Python standard library only (tkinter).

## Run

Double-click `Start Punch Clock.bat`, or run:

```
pythonw punchclock.pyw
```

Needs Python 3.10 or newer on Windows.

## What it does

- Samples the focused window once a second and sorts each app into focus, neutral or distraction. Click an app in the list to re-sort it.
- Counts meetings (Meet, Zoom, Teams) and AI runs as worked time.
- Pause button. Paused time is logged separately and never counted.
- XP, levels, streaks, badges and loot drops.
- Mini view: a see-through strip with Sprocket and the timer for the top edge of the screen.
- CSV export and a "Copy today" text summary.

## Settings

Click **Settings** in the footer, click the Week/Today line, or right-click Sprocket and pick **Settings (hours)**.

- **Weekly goal**: hours from Monday to Sunday. Default 20.
- **Daily goal**: either *Auto*, which spreads what is left of the week over the days left, or *Fixed*, a set number of hours every day.

## Data

Everything is saved next to the script in `punchclock_data.json`. Exports go to the `exports` folder. Neither belongs in this repo.

## License

MIT. See `LICENSE`.
