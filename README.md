# Punch Clock (Sprocket)

A clock-in, clock-out tracker with a mascot. Sprocket is a one-eyed blob who watches which app is in front and comments on it.

Single file, Python standard library only (tkinter).

## Run

Double-click `Start Punch Clock.bat`, or run:

```
pythonw punchclock.pyw
```

Needs Python 3.10 or newer. Built for Windows. macOS and Linux run it with `python3 punchclock.pyw` (Linux needs `python3-tk`, and `xprop` for app names).

## What it does

- Samples the focused window once a second and sorts each app into focus, neutral or distraction. Click an app in the list to re-sort it.
- Counts meetings (Meet, Zoom, Teams) and AI runs as worked time.
- Pause button. Paused time is logged separately and never counted.
- XP, levels, streaks, badges and loot drops.
- Mini view: a see-through strip with Sprocket and the timer for the top edge of the screen.
- CSV export and a "Copy today" text summary.

## Two Sprockets

A picker asks which Sprocket you want each time you start it. It highlights the one you used last, so Enter keeps it.

- **Classic Sprocket**: wholesome, wobbly, quietly proud of you.
- **Degen Sprocket**: crude, dark, and somehow still rooting for you. Swearing-adjacent, gallows humour, crypto slang, real pep talks. Different lines, app comments and level titles.

Skip the picker with a flag:

```
pythonw punchclock.pyw --degen
pythonw punchclock.pyw --classic
```

Right-click Sprocket to switch while it is running. XP, hours and badges are shared between the two.

## Settings

Click **Settings** in the footer, click the Week/Today line, or right-click Sprocket and pick **Settings (hours)**.

- **Weekly goal**: hours from Monday to Sunday. Default 20.
- **Daily goal**: either *Auto*, which spreads what is left of the week over the days left, or *Fixed*, a set number of hours every day.

## Data

Everything is saved next to the script in `punchclock_data.json`. Exports go to the `exports` folder. Neither belongs in this repo.

## License

MIT. See `LICENSE`.
