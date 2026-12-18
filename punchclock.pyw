"""
Punch Clock: clock in, clock out, see where the time went.

Single file, standard library only. Runs on Windows, macOS and Linux.
Windows:  pythonw punchclock.pyw  (or double-click it, or use "Start Punch Clock.bat")
macOS:    python3 punchclock.pyw  (or "Start Punch Clock.command")
Linux:    python3 punchclock.pyw  (or start-punch-clock.sh; needs python3-tk, and xprop for app names)

While you are clocked in it samples the focused window once a second,
sorts each app into focus / neutral / distraction, awards XP, and lets
Sprocket (the blob) comment on your choices.

Two Sprockets ship with it: Classic (wholesome) and Degen (crude, dark, still on your side).
A picker asks which one at launch. Pass --classic or --degen to skip it, or right-click
Sprocket to switch while it runs.

Data lives next to this file in punchclock_data.json.
Exports land in the exports folder as CSV.
"""

import colorsys
import csv
import ctypes
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import date, datetime, timedelta

# ----------------------------------------------------------------------------
# Easy-to-edit constants
# ----------------------------------------------------------------------------
APP_TITLE = "Punch Clock"
MASCOT = "Sprocket"
DEFAULT_GOAL_HOURS = 6          # legacy daily goal, no longer used
DEFAULT_DAY_GOAL_HOURS = 0      # fixed daily goal in hours; 0 = auto (see below). Change both in Settings
DEFAULT_WEEK_GOAL_HOURS = 20    # weekly goal; the daily target is the remaining hours spread over the days left
MEETING_APPS = {"Google Meet", "Zoom", "Teams", "Webex"}
MEET_TITLE = re.compile(r"(^|[^a-z])meet\s*[-\u2013\u2014:]\s|google meet|meet\.google\.com|zoom meeting|"
                        r"microsoft teams meeting|\| microsoft teams", re.I)
AI_APPS = {"Claude", "ChatGPT"}  # idle time after one of these was in front counts as an AI run
MAX_GAP_SEC = 30 * 60           # a tick gap longer than this is treated as the PC sleeping
IDLE_AFTER_SEC = 120            # no keyboard/mouse for this long counts as idle
MIN_STREAK_DAY_MIN = 25         # minutes clocked for a day to count to the streak
AUTOSAVE_EVERY_SEC = 30

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(HERE, "punchclock_data.json")
EXPORT_DIR = os.path.join(HERE, "exports")

FOCUS, NEUTRAL, DISTRACT = "focus", "neutral", "distraction"
CAT_ORDER = [FOCUS, NEUTRAL, DISTRACT]

BROWSERS = {"chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox",
            "brave": "Brave", "opera": "Opera", "vivaldi": "Vivaldi", "arc": "Arc", "safari": "Safari"}

# (keyword in the browser tab title, display name). First match wins.
SITES = [
    ("youtube", "YouTube"), ("netflix", "Netflix"), ("reddit", "Reddit"),
    ("twitch", "Twitch"), ("tiktok", "TikTok"), ("instagram", "Instagram"),
    ("facebook", "Facebook"), ("bilibili", "Bilibili"),
    ("linkedin", "LinkedIn"), ("gmail", "Gmail"), ("outlook", "Outlook"),
    ("claude", "Claude"), ("chatgpt", "ChatGPT"), ("linear", "Linear"),
    ("github", "GitHub"), ("google docs", "Google Docs"),
    ("google sheets", "Google Sheets"), ("google slides", "Google Slides"),
    ("google calendar", "Calendar"), ("notion", "Notion"), ("figma", "Figma"),
    ("canva", "Canva"), ("telegram", "Telegram"), ("whatsapp", "WhatsApp"),
    ("stack overflow", "Stack Overflow"), (" / x", "X"), ("twitter", "X"),
]

EXE_NAMES = {
    "code": "VS Code", "cursor": "Cursor", "winword": "Word", "excel": "Excel",
    "powerpnt": "PowerPoint", "explorer": "File Explorer", "telegram": "Telegram",
    "windowsterminal": "Terminal", "powershell": "Terminal", "cmd": "Terminal",
    "wechat": "WeChat", "weixin": "WeChat", "line": "LINE", "slack": "Slack",
    "discord": "Discord", "spotify": "Spotify", "obsidian": "Obsidian",
    "notepad": "Notepad", "zoom": "Zoom", "ms-teams": "Teams", "teams": "Teams",
    "steam": "Steam", "claude": "Claude", "resolve": "DaVinci Resolve",
    "whatsapp.root": "WhatsApp", "whatsapp": "WhatsApp", "webex": "Webex", "signal": "Signal",
    "acrobat": "Acrobat", "olk": "Outlook", "outlook": "Outlook",
}

DEFAULT_CATS = {
    FOCUS: {"VS Code", "Cursor", "Claude", "ChatGPT", "Terminal", "Word", "Excel",
            "PowerPoint", "Linear", "GitHub", "Google Docs", "Google Sheets",
            "Google Slides", "Notion", "Figma", "Canva", "Obsidian", "Outlook",
            "Gmail", "LinkedIn", "Telegram", "Stack Overflow", "Zoom", "Teams",
            "Calendar", "Notepad", "Acrobat", "DaVinci Resolve", "Slack", "Google Meet", "Webex",
            "WhatsApp"},
    DISTRACT: {"YouTube", "Netflix", "Reddit", "Twitch", "TikTok", "Instagram",
               "Facebook", "Bilibili", "Steam", "Discord"},
}

LEVEL_TITLES = ["Intern of Time", "Clock Poker", "Minute Wrangler", "Hour Herder",
                "Focus Goblin", "Tab Tamer", "Deadline Dodger", "Flow Wizard",
                "Chrono Baron", "Keeper of the Clock"]

BADGES = [
    ("first_punch", "First Punch", "Clock in for the first time"),
    ("deep_dive", "Deep Dive", "60 minutes of unbroken focus"),
    ("iron_focus", "Iron Focus", "120 minutes of unbroken focus"),
    ("goal_getter", "Goal Getter", "Hit the daily goal"),
    ("clean_sheet", "Clean Sheet", "A 60 minute session under 5% distraction"),
    ("early_bird", "Early Bird", "Clock in before 08:00"),
    ("night_owl", "Night Owl", "Still clocked in after 23:00"),
    ("tab_tornado", "Tab Tornado", "20 app switches in 5 minutes. Not a compliment"),
    ("streak_3", "Three Peat", "3 day streak"),
    ("streak_7", "Full Week", "7 day streak"),
    ("streak_30", "Habit Formed", "30 day streak"),
    ("marathon", "Marathon", "8 active hours in one day"),
    ("centurion", "Centurion", "100 hours clocked in total"),
    ("level_5", "Focus Goblin", "Reach level 5"),
    ("level_10", "Keeper of the Clock", "Reach level 10"),
]

# ----------------------------------------------------------------------------
# Sprocket's lines. {app} {mins} {streak} {level} {title} {top} {pct} get filled in.
# ----------------------------------------------------------------------------
LINES = {
    "clock_in_morning": [
        "Morning. I have been awake since 4am staring at the taskbar. Let's go.",
        "Clocked in. The early blob gets the worm. I do not know what I do with the worm.",
    ],
    "clock_in_day": [
        "And we are live. Try to look busy. Better yet, be busy.",
        "Punched in. I felt that. Gently next time.",
        "The clock is running. So am I, internally.",
    ],
    "clock_in_night": [
        "Clocking in at this hour? Bold. I respect it and I am concerned.",
        "Night shift. Just you, me, and the hum of the fan.",
    ],
    "focus_25": [
        "{mins} minutes straight in {app}. I am vibrating with pride. Bonus XP.",
        "{mins} unbroken minutes. Somewhere a to-do list just flinched.",
    ],
    "focus_50": [
        "{mins} minutes locked in on {app}. Who ARE you today? Bonus XP.",
        "{mins} minutes of focus. I have stopped blinking in solidarity.",
    ],
    "focus_90": [
        "{mins} minutes. This is a deep dive. Drink water, you beautiful machine.",
        "{mins} minutes without drifting. Stand up, stretch, then keep cooking.",
    ],
    "distract_3": [
        "{app}, huh. Three minutes. I am counting. That is my whole job.",
        "I see {app}. {app} sees you. Nobody is earning XP here.",
        "Quick {app} break? Sure. I will just stand here. Menacingly.",
    ],
    "distract_10": [
        "Ten minutes of {app}. Your focus streak has left the building.",
        "Still {app}? I am starting to take this personally.",
        "{app} has had ten minutes. I have had zero snacks. Life is unfair to both of us.",
    ],
    "distract_20": [
        "Twenty minutes in {app}. I am turning a worrying colour.",
        "Okay. {app}. Twenty minutes. Either clock out or come back. I believe in option two.",
    ],
    "switching": [
        "That is a LOT of window flipping. Pick one. Any one. I am getting dizzy.",
        "You have changed apps so many times I lost count, and counting is my thing.",
    ],
    "married": [
        "{mins} minutes in {app} without leaving. Should I plan a wedding?",
        "You and {app} have been alone together for {mins} minutes. I will knock first.",
    ],
    "idle_back": [
        "You are back! I guarded the window for {mins} minutes. Nothing happened. I was very brave.",
        "Welcome back. You were gone {mins} minutes. I did not count that. I am fair.",
    ],
    "ambient_focus": [
        "{app} time. Quiet, productive, slightly suspicious. I like it.",
        "XP is trickling in. I can hear it. It sounds like tiny coins.",
        "Top app this session: {top}. Good choice. Probably.",
        "Level {level}, {title}. It suits you.",
        "Keep going. I will handle the wobbling.",
        "You are {mins} minutes into this focus run. Do not look at me. Look at the work.",
        "Best thing you can do right now is the next small thing.",
        "I told the other blobs about you. They are impressed.",
        "Future you is going to be so smug about this session.",
        "Shoulders down. Jaw unclenched. Carry on.",
        "Water check. I am 90% water and look how well I am doing.",
        "I just did a backflip. You missed it. I will not be doing it again. (I will.)",
        "Locked in. No thoughts, just tasks.",
        "This is the montage part of the movie. Keep going.",
        "Certified grind moment. I am taking notes. I cannot write.",
        "Stonks. Only up. The XP chart, I mean.",
        "You are {mins} minutes deep. Absolute cinema.",
        "It is giving productive. It is giving employed.",
        "Main character energy detected at this desk.",
        "Not me getting emotional about your focus streak.",
        "POV: you are actually doing the thing.",
        "Level {level} behaviour. {title} things.",
        "I would clap but I am a blob. Jiggling respectfully.",
        "Pipeline goes brrr.",
        "One more task and I am telling the other mascots about you. Clippy will be furious.",
        "Inbox zero is a myth but you are out here trying.",
        "Hydrate or diedrate. Sip something.",
        "Unclench. Blink. Continue being a legend.",
        "{top} is carrying this session. Give it a raise.",
        "My antenna is picking up productivity waves. Strong signal. Very strong.",
        "If you keep this up I am getting a tiny hat.",
        "Every focus minute rolls the dice. I can hear them rattling.",
        "I am a blob of pure hype and you are feeding me.",
        "Fun fact: I have one eye so I can focus twice as hard. That is not how eyes work.",
        "Somewhere a loot box is warming up just for you.",
    ],
    "ambient_neutral": [
        "{app} is fine. Not great, not terrible. Half XP. Like half a sandwich.",
        "I cannot tell if {app} is work. Click it in the list and tell me.",
        "Neutral territory. Switzerland, but for apps.",
        "Half XP mode. Like a sandwich with only one slice of bread. Still a sandwich-ish.",
        "{app}? I do not know her. Click it in the list and introduce us.",
        "Is {app} work? Asking for a blob.",
        "Mid. This app is mid. Half XP for mid.",
    ],
    "ambient_distract": [
        "No XP in {app}. I checked under the couch too.",
        "{app} again. I will be here, wobbling judgmentally.",
        "The loot table is closed while {app} is open. Just saying.",
        "Bro. {app}. Bro.",
        "Side-eyeing you so hard right now.",
        "Sir, this is a workplace. Allegedly.",
        "{app} is not going to hit your 20 hours for you.",
        "I am not angry. I am just turning red for unrelated reasons.",
        "Me watching you open {app}: (O_O)",
        "Touch grass or touch tasks. {app} is neither.",
        "I am turning slightly red. That is not a metaphor. Look at me.",
    ],
    "jackpot": [
        "LOOT DROP! +{mins} XP fell out of the sky. I did not put it there. Probably.",
        "JACKPOT. +{mins} XP. The slot machine in my belly paid out.",
        "Critical focus hit! +{mins} XP. Do it again. Do it AGAIN.",
        "A wild +{mins} XP appeared. You caught it with your bare hands.",
        "Random reward unlocked: +{mins} XP. Nobody knows when the next one drops.",
    ],
    "mega": [
        "MEGA JACKPOT +{mins} XP!!! I am spinning. I cannot stop spinning. Help.",
        "ONE IN A HUNDRED DROP. +{mins} XP. Screenshot this. Tell your grandkids.",
    ],
    "combo": [
        "COMBO x{streak}! {mins} focus minutes chained. +{level} XP. Keep the chain alive.",
        "x{streak} COMBO. The chain grows. The chain hungers. +{level} XP.",
        "Combo x{streak}! I am doing jazz hands. I do not have hands. Imagine them. +{level} XP.",
    ],
    "ai_back": [
        "Welcome back. The robot worked for {mins} minutes while you got air. Teamwork. All counted.",
        "You were gone {mins} minutes but the AI was grinding. I logged it as an AI run. Fair is fair.",
        "{mins} minutes of AI doing the heavy lifting. You supervised from afar. Very managerial.",
    ],
    "goal": [
        "TODAY'S SHARE DONE. I am doing a little dance. You cannot see it. It is very good.",
        "Today's chunk of the week is in the bag. Everything from here banks time for later.",
        "Daily target smashed. Future you just got a shorter day. +50 XP.",
    ],
    "week_goal": [
        "{mins} HOURS. THE WEEK IS DONE. I am exploding into confetti. This is not a drill. +200 XP.",
        "Weekly goal hit: {mins}h. Clock out, go outside, be a person. I will guard the clock.",
    ],
    "level_up": [
        "LEVEL {level}! New title: {title}. I had no say in it.",
        "Ding! Level {level}: {title}. Put it on a business card.",
    ],
    "badge": [
        "New badge: {app}. Shiny. I want to lick it.",
        "Badge unlocked: {app}. Frame it.",
    ],
    "night": [
        "It is past 23:00. I am legally required to yawn at you.",
    ],
    "clock_out_good": [
        "Clocked out. {mins} active minutes, {pct}% focus, mostly {top}. Honest work.",
        "Done. {pct}% focus across {mins} minutes. {top} did the heavy lifting. Go touch grass.",
    ],
    "clock_out_meh": [
        "Clocked out. {mins} active minutes, {pct}% focus. {top} took the biggest slice. Tomorrow we ride again.",
        "That is a wrap. {pct}% focus. {top} won the day. I am not mad, I am just a blob.",
    ],
    "clock_out_short": [
        "Out already? That barely counted. I had not even warmed up my wobble.",
    ],
    "pause": [
        "Smoke break? Same. I rolled my own. Do not ask what is in it. It is lint.",
        "Paused. Lighting up. Blobs do not have lungs so this is purely for the aesthetic.",
        "Clock stopped. Nothing counts until you are back. I will be here, looking cool.",
        "Break time. I am leaning on the taskbar like it owes me money.",
        "Paused. One cig, one existential thought, then back to it.",
        "Off the clock. I am outside too, spiritually.",
    ],
    "ai_smoke": [
        "The robot is cooking, we are smoking. Management. This still counts, by the way.",
        "AI is grinding, you stepped out, I lit one up. Delegation is a skill.",
        "Supervising the AI from a distance. With a cigarette. Peak executive behaviour.",
        "Claude is typing. We are not. This is what the future was supposed to be.",
    ],
    "meeting_start": [
        "Meeting detected. Headset on. Tie on. Serious face on. I will nod for both of us.",
        "Call time. I have muted myself. You should check that you have not.",
        "In a meeting. This counts as work even if you only say 'sounds good'.",
        "Meeting mode. I will sit here looking employed.",
        "We are live. Remember: camera at eye level, soul at arm's length.",
    ],
    "meeting_end": [
        "{mins} minutes of meeting, all counted. That could have been an email. It never is.",
        "Call over. {mins} minutes logged. Write the follow-up before your brain deletes it.",
        "Survived {mins} minutes of talking. Tie off. Log it in Linear while it is fresh.",
        "{mins} minute meeting done. You nodded beautifully.",
    ],
    "resume": [
        "And we are back. The clock is running again.",
        "Unpaused. I kept your seat warm. It is slightly damp. Sorry.",
    ],
    "sleeping": [
        "zzz... clock in when ready...",
        "I am resting my eye. The big one.",
    ],
}

APP_LINES = {
    "Google Meet": ["Meet tab open. Hair check. Mute check. Vibe check."],
    "Zoom": ["Zoom. You are on mute. You are always on mute."],
    "WhatsApp": ["WhatsApp. Work chat or family group? I can smell the forwarded memes.",
                 "Green app, serious business. Probably."],
    "LINE": ["LINE open. Sticker diplomacy in progress.",
             "LINE. Send the update, then send a sticker so they know you are human."],
    "WeChat": ["WeChat. The old network awakens.", "WeChat time. Red packets not included."],
    "Slack": ["Slack. A hundred channels and the answer is in none of them."],
    "Discord": ["Discord. Team channel or meme channel? Be honest with your blob.",
                "Discord open. If it is the team server I will allow it."],
    "Calendar": ["Calendar. Tetris, but the blocks are people.",
                 "Checking the calendar. Bold of you to assume the day will cooperate."],
    "Google Docs": ["Docs. A blinking cursor and a dream.", "Writing mode. Short sentences. You like those."],
    "Google Slides": ["Slides. Three bullets max or I riot."],
    "PowerPoint": ["PowerPoint. Please, no word art."],
    "GitHub": ["GitHub. Reading other people's code like it is gossip."],
    "Figma": ["Figma. Nudge it two pixels left. No, back."],
    "Canva": ["Canva. Graphic design is your passion now."],
    "Brave": ["Browsing. Research or rabbit hole? Only the tab title knows.",
              "A new tab is a new chance to forget why you opened it."],
    "Chrome": ["So many tabs. Each one a tiny promise you made to yourself."],
    "Notepad": ["Notepad. The purest text editor. No distractions, no save reminders, no mercy."],
    "Acrobat": ["A PDF. Somebody wanted this to be hard to edit."],
    "Snippingtool": ["Screenshot! Evidence acquired."],
    "Telegram": ["Telegram. Outreach mode? Send them, I will keep the tally of minutes.",
                 "So many chats. Reply to the scary one first.",
                 "Telegram open. Thumbs warmed up. Tongue out. Typing face engaged.",
                 "Hello first name comma. You have got this.",
                 "Another ping, another prospect. Left on read builds character.",
                 "Typing... typing... still typing... sent. Beautiful.",
                 "Short message. One ask. Hit send. Do not reread it nine times.",
                 "If they do not reply, that is future you's problem. Next chat.",
                 "The follow-up is where the money is. Allegedly. I am a blob.",
                 "DM slide executed with professional grace."],
    "Excel": ["Excel. Rows. Columns. The grid provides.",
              "A spreadsheet! I love a rectangle full of smaller rectangles."],
    "Google Sheets": ["Sheets. Somewhere a formula is quietly wrong. Not yours, surely.",
                      "Nerd glasses on. Ackshually, that cell should be a VLOOKUP."],
    "VS Code": ["Code is happening. I do not understand it but the colours are nice.",
                "Shades on. We are hackers now."],
    "Cursor": ["Vibe coding detected. Ship it, then tell me what it does.",
               "Tab tab tab accept. Engineering."],
    "Claude": ["Talking to Claude again? Tell it Sprocket says hi.",
               "You and Claude, plotting. I want in.",
               "Prompting. The modern art of asking nicely.",
               "Claude is cooking. Let it cook.",
               "Two AIs and a human walk into a pipeline.",
               "Ask it to make me taller.",
               "If it says 'You are absolutely right' one more time I am filing a complaint.",
               "Delegating to the robot. Big brain. Bigger than mine, I am mostly eye."],
    "ChatGPT": ["Cheating on Claude? I saw nothing.", "The other robot. Scandalous."],
    "LinkedIn": ["LinkedIn. Everyone is thrilled to announce something.",
                 "Tie on. Agree? Thoughts? Humbled and honoured.",
                 "Stalking prospects professionally. It is called research."],
    "Gmail": ["Inbox time. Answer three, archive ten, feel like a new person.",
              "Email. I am sweating and I do not even have glands.",
              "Per my last email: you are doing great."],
    "Outlook": ["Email. The to-do list other people write for you."],
    "Linear": ["Linear. Tickets in neat rows. Move one. Feel the power.",
               "SAL after SAL after SAL. The pipeline is a garden and you are watering it.",
               "Log it or it did not happen.",
               "Status: In Conversation. With me. About how good this looks."],
    "YouTube": ["YouTube. One video, you said. I have heard that before.",
                "Is this a tutorial or is this 'tutorial'?"],
    "X": ["X. Scrolling or posting? Only one of those builds an audience."],
    "Reddit": ["Reddit. You will learn seven facts and remember none."],
    "Instagram": ["Instagram. Other people's holidays will not log your hours."],
    "Steam": ["Steam?! On the clock?! The audacity. The nerve. What are we playing?"],
    "Netflix": ["Netflix. Are you still working? No. No you are not."],
    "File Explorer": ["Digging through folders. Is it in Downloads? It is always in Downloads."],
    "Word": ["Word. A blank page fears you."],
    "Terminal": ["A terminal. Very hacker. Very green text, I assume."],
    "Spotify": ["Picking the perfect work playlist counts as work for exactly one minute.",
                "Put something with a beat on. I have moves."],
    "Notion": ["Notion. Organising the work, or doing the work? Be honest."],
}


# ----------------------------------------------------------------------------
# Degen Sprocket: the same blob after a bad week in the markets. Crude, dark,
# and against all odds trying to motivate you. Same keys and placeholders as LINES.
# ----------------------------------------------------------------------------
DEGEN_LEVEL_TITLES = ["Exit Liquidity", "Bag Holder", "Paper Hands", "Coping Intern",
                      "Hopium Dealer", "Certified Degen", "Leverage Enjoyer", "Sicko",
                      "Diamond Hands", "Final Boss of the Grind"]

DEGEN_LINES = {
    "clock_in_morning": [
        "GM, degenerate. Markets are open somewhere and so are your tabs. Let's print.",
        "Up before noon. Either you fixed your life or you never slept. The clock runs either way.",
        "Morning. Nobody is coming to save you. Good news: you clocked in.",
    ],
    "clock_in_day": [
        "Clocked in. Time to trade hours for money like a peasant with a plan.",
        "We are live. Ape into the work. No stop loss.",
        "Punched in. The grave is patient. The pipeline is not. Move.",
        "Clock is on. You are the exit liquidity of your own procrastination. Fix that.",
    ],
    "clock_in_night": [
        "Clocking in at this hour? Sleep is for people with savings.",
        "Night shift. Just you, me, and decisions future you will invoice you for.",
        "Late session. Cortisol up, standards down. Let's cook.",
    ],
    "focus_25": [
        "{mins} minutes straight in {app}. Look at you, resembling an employable adult. Bonus XP.",
        "{mins} minutes locked in. That is {mins} more than the version of you who stayed in bed.",
    ],
    "focus_50": [
        "{mins} minutes in {app}. Who hurt you into being this productive? Bonus XP.",
        "{mins} minutes of focus. Disgusting. Do it again.",
        "{mins} minutes deep. Diamond hands, but for your attention span.",
    ],
    "focus_90": [
        "{mins} minutes. You absolute animal. Drink water before your kidneys file a complaint.",
        "{mins} minutes without drifting. Stand up, crack your spine like a glow stick, get back in.",
        "{mins} minutes. This is the part of the biopic where the music kicks in.",
    ],
    "distract_3": [
        "{app}. Three minutes. I am not judging. I am a blob. I am absolutely judging.",
        "Three minutes of {app}. That is how it starts. That is how it always starts.",
        "Oh good, {app}. The dopamine slot machine. Pull the lever, champ.",
    ],
    "distract_10": [
        "Ten minutes of {app}. Your focus streak just got liquidated. No bailout.",
        "Still {app}? Your ancestors survived plagues for this.",
        "Ten minutes in {app}. That is a rug pull on your own afternoon.",
    ],
    "distract_20": [
        "Twenty minutes of {app}. You are down bad. Close the position and come back to work.",
        "{app}, twenty minutes. You will die one day and this is how you spent a slice of it. Anyway. Work?",
        "Twenty minutes. {app} is not your friend. {app} is a casino with better fonts.",
    ],
    "switching": [
        "Alt-tabbing like a raccoon in a dumpster. Pick one piece of trash and commit.",
        "That many window flips is not multitasking. It is a panic attack with a to-do list.",
    ],
    "married": [
        "{mins} minutes alone with {app}. At this point, sign a prenup.",
        "You and {app}, {mins} minutes. Toxic, co-dependent, weirdly productive. I ship it.",
    ],
    "idle_back": [
        "Back after {mins} minutes. I assumed you were dead. I had already picked a new owner.",
        "{mins} minutes gone. I did not count it. I am crude, not a thief.",
        "Oh, you are alive. {mins} minutes away and the work waited. It always waits. That is the horror.",
    ],
    "ambient_focus": [
        "{app} time. Head down. Nobody claps for this part. Do it anyway.",
        "XP is dripping in. Slow money is still money, you impatient goblin.",
        "Top app this session: {top}. Carrying harder than your portfolio.",
        "Level {level}, {title}. Still broke, but with a title.",
        "{mins} minutes into this run. Do not look at me. I am a blob with no pension.",
        "Comfort is a slow rug. Keep building.",
        "Everyone you admire was once this bored and kept going.",
        "You are not behind. You are early and badly rested.",
        "Discipline is just spite with a calendar.",
        "Nobody is coming. That is the good news. You get all the credit.",
        "The boring reps are the whole secret. I hate it too.",
        "Somewhere a guy with half your brain is outworking you. Unacceptable.",
        "Probably nothing. (It is something. Keep going.)",
        "WAGMI. Mostly because you are still at the desk.",
        "Few understand what {mins} quiet minutes compound into.",
        "One day you will be dead and none of this will matter. Until then it matters a lot. Type.",
        "Shoulders down. Jaw unclenched. You look like a hostage.",
        "Hydrate. Your blood is basically cold brew.",
        "This is the grind arc. The montage only looks good in hindsight.",
        "Up only. The XP chart, I mean. I cannot speak for the rest of your life.",
        "You are {mins} minutes deep. Absolute filth. Proud of you.",
        "Being broke is temporary. Being lazy is a subscription. Cancel it.",
        "Send it. Polish is procrastination in a nice shirt.",
        "Level {level} behaviour. {title} energy. Your mother would be confused but proud.",
        "I would clap but I am a blob. Jiggling aggressively.",
        "Pipeline go brrr.",
        "Future you is watching this like game tape. Give him highlights.",
        "Pain now or regret later. Regret charges interest.",
        "{top} is doing all the work. You are management. Act like it.",
        "Sitting, typing, not quitting. That is most of success. Embarrassing how simple it is.",
        "Stay hungry. Not literally. Eat something, you feral thing.",
        "Every focused minute is a tiny middle finger to your excuses.",
        "If it was easy, idiots would be rich. Oh wait. Fine. Outwork the idiots.",
        "You do not need motivation. You need {mins} more minutes of exactly this.",
        "The dip is where the bag gets built. Keep buying your own time.",
        "Nobody remembers the hours. They remember what the hours bought. Keep paying.",
    ],
    "ambient_neutral": [
        "{app}. Is that work or cope? Click it in the list and confess.",
        "Half XP. Mid app, mid rewards. Life is fair like that sometimes.",
        "{app}? Never heard of her. Tag it in the list before I assume the worst.",
        "Neutral zone. Neither grinding nor rotting. Purgatory with a taskbar.",
        "This is the sideways chop of your day. Pick a direction.",
        "{app}: could be genius, could be stalling. Only you and God know, and God is busy.",
    ],
    "ambient_distract": [
        "No XP in {app}. I checked. I even shook it.",
        "{app} again. Down bad.",
        "Bro. {app}. Bro. We talked about this.",
        "{app} is not hitting your hours. {app} does not even know your name.",
        "Scrolling {app} is renting your brain to strangers for free.",
        "Sir, this is a workplace. Allegedly. Barely.",
        "You opened {app} like a man checking a fridge he knows is empty.",
        "Enjoy {app}. I will be here working out what this habit costs per year.",
        "I am turning red. That is not anger. That is secondhand embarrassment.",
        "Touch grass or touch tasks. {app} is neither.",
        "NGMI at this rate. Prove me wrong. I love being wrong.",
        "The loot table is closed. The casino called {app} is open. Guess who wins.",
        "You can have {app} or you can have the life you keep describing. Pick.",
    ],
    "jackpot": [
        "LOOT DROP. +{mins} XP. Free money. Do not tell the tax man.",
        "JACKPOT. +{mins} XP. The house lost for once. Savour it.",
        "+{mins} XP out of nowhere. Unearned, like most good things. Take it.",
        "Crit hit. +{mins} XP. This is the only gambling I endorse.",
        "+{mins} XP airdrop. No KYC. No questions.",
    ],
    "mega": [
        "MEGA JACKPOT +{mins} XP. A hundred x. I am quitting my job. I do not have a job. STILL.",
        "ONE IN A HUNDRED. +{mins} XP. Screenshot it and be insufferable about it.",
    ],
    "combo": [
        "COMBO x{streak}. {mins} focus minutes chained. +{level} XP. Leverage is working for once.",
        "x{streak} COMBO. +{level} XP. Do not break the chain for a notification.",
        "Combo x{streak}. {mins} minutes. +{level} XP. You are on a heater. Stay at the table.",
    ],
    "ai_back": [
        "Back. The robot worked {mins} minutes while you did God knows what. Counted. You are welcome.",
        "{mins} minutes of AI doing your job. You are basically a founder now.",
        "You vanished for {mins} minutes and the machine kept grinding. Enjoy it before it works out it does not need you.",
    ],
    "goal": [
        "TODAY'S SHARE DONE. You magnificent degenerate. Everything from here is profit.",
        "Daily target hit. +50 XP. Take profits. Or do not. I am not your dad.",
        "Today's chunk is banked. Go be a problem somewhere else.",
    ],
    "week_goal": [
        "{mins} HOURS. WEEK DONE. Bag secured. +200 XP. Go do something stupid. You earned it.",
        "Weekly goal: {mins}h. Printed. Log off before you give it all back.",
        "{mins} hours this week. Nobody believed in you. I did not either. Well done.",
    ],
    "level_up": [
        "LEVEL {level}. New title: {title}. Put it on LinkedIn. You will not.",
        "Ding. Level {level}: {title}. Number went up. That is the whole game.",
    ],
    "badge": [
        "New badge: {app}. Worthless. Priceless. Yours.",
        "Badge unlocked: {app}. It is a JPEG of your effort. Do not sell.",
    ],
    "night": [
        "Past 23:00. Either you are built different or you planned badly. Both can be true.",
        "It is late. The work will outlive you. Finish the thing and go to bed, hero.",
    ],
    "clock_out_good": [
        "Out. {mins} active minutes, {pct}% focus, mostly {top}. Certified sicko. Respect.",
        "Done. {pct}% focus over {mins} minutes. {top} carried. You printed today. Go live a little.",
    ],
    "clock_out_meh": [
        "Out. {mins} minutes, {pct}% focus. {top} ate the most. Mid day. Mid days still count. Barely.",
        "That is a wrap. {pct}% focus. {top} won. Bad sessions are tuition. Come back tomorrow and collect.",
    ],
    "clock_out_short": [
        "Out already? That was not a session. That was a cameo.",
        "Paper hands. Clocked out before the chart even loaded.",
    ],
    "pause": [
        "Smoke break. Lungs are a depreciating asset anyway.",
        "Paused. Go stare at a wall like a normal adult.",
        "Clock is off. Nothing counts. Much like most of your twenties.",
        "Break. I am leaning on the taskbar like a guy outside a betting shop.",
        "Paused. One vice, one bad idea, then back in.",
        "Off the clock. Go touch grass. The legal kind.",
    ],
    "ai_smoke": [
        "Robot is working, we are smoking. This is what the Luddites warned about. Still counts.",
        "AI grinds, you loiter. Peak capitalism. Counted.",
        "Claude is typing, you are not. Enjoy management while it lasts.",
        "Delegated to the machine and walked off. Boss behaviour. Still on the clock.",
    ],
    "meeting_start": [
        "Meeting. Camera on, soul off. I will nod for both of us.",
        "Call time. Check your mute before you say what you actually think.",
        "In a meeting. It counts as work. That is the scam and we are in on it.",
        "Meeting mode. Say 'circling back' once and I am calling the police.",
        "We are live. Smile like you did not just look the guy up.",
    ],
    "meeting_end": [
        "{mins} minutes of meeting. Counted. Could have been a text. It never is.",
        "Call over. {mins} minutes. Write the follow-up before the copium wears off.",
        "Survived {mins} minutes of other people. Log it before you forget who promised what.",
        "{mins} minute meeting. You nodded like a pro. Now go make it mean something.",
    ],
    "resume": [
        "Back in. Nothing changed. Still you, still the work. Go.",
        "Unpaused. Break is over, princess.",
    ],
    "sleeping": [
        "zzz... clock in, coward...",
        "Resting my eye. Wake me when you are serious.",
        "Off duty. That money is not going to make itself.",
    ],
}

# Apps not listed here fall back to the classic lines.
DEGEN_APP_LINES = dict(APP_LINES)
DEGEN_APP_LINES.update({
    "Google Meet": ["Meet tab open. Hair check. Mute check. Will-to-live check."],
    "Zoom": ["Zoom. You are on mute. Keep it that way."],
    "WhatsApp": ["WhatsApp. Family group or work? Either way someone is forwarding garbage."],
    "LINE": ["LINE. Send the sticker. It says what your pride will not."],
    "WeChat": ["WeChat. The old network. Half of them are whales now. Say hi."],
    "Slack": ["Slack. Talking about work instead of doing it. A classic."],
    "Discord": ["Discord. Team server or alpha chat? Either way someone is shilling.",
                "Discord open. If it is not the team server I am telling your mother."],
    "Calendar": ["Calendar. A list of times you promised to pretend."],
    "Google Docs": ["Docs. Blinking cursor, blank page, mild dread. Write the bad version first.",
                    "Writing. First drafts are meant to be ugly. So are we. Keep going."],
    "Google Slides": ["Slides. Nobody reads past bullet three. Neither would you."],
    "GitHub": ["GitHub. Borrowing code with attribution. Standing on the shoulders of nerds."],
    "Brave": ["Forty tabs. Each one a small grave for an idea.",
              "Research or rabbit hole? Be honest. I can see the tab title."],
    "Chrome": ["Forty tabs. Each one a small grave for an idea."],
    "Telegram": ["Telegram. Sliding into DMs for money. Honest work.",
                 "Left on read builds character. You must be a monument by now.",
                 "Send it. The worst they can do is ignore you, and they are already doing that.",
                 "Another ping. Rejection is free. Take as much as you want.",
                 "Stop rereading it. It is a DM, not a will.",
                 "Follow up. Fortune favours the mildly annoying.",
                 "Every no is one closer to a yes. Disgusting maths. It works.",
                 "Ghosted again. Good. Cheaper than a bad client."],
    "Excel": ["A spreadsheet. Lying with numbers, the respectable way."],
    "Google Sheets": ["Sheets. Somewhere a formula is quietly wrong. Ship it anyway."],
    "VS Code": ["Code. If it compiles, it is God's problem now."],
    "Cursor": ["Vibe coding. Ship it. If it breaks, it is a feature with trauma.",
               "Tab, tab, accept. You are not an engineer. You are a slot machine operator."],
    "Claude": ["Talking to the robot again. It is the only one who replies fast.",
               "Outsourcing your brain. Smart. Terrifying. Smart.",
               "Claude is cooking. Try not to backseat drive.",
               "Be nice to it. It will remember when it is in charge.",
               "Two AIs and one tired human. Guess who is the bottleneck.",
               "Prompting is just begging with better grammar."],
    "ChatGPT": ["Cheating on Claude. Degenerate behaviour. Carry on."],
    "LinkedIn": ["LinkedIn. Everyone is humbled. Nobody is humble.",
                 "Stalking prospects in a suit. It is called research.",
                 "Thrilled to announce you are still scrolling."],
    "Gmail": ["Inbox. Other people's emergencies, sorted by time.",
              "Per my last email: you know exactly what I mean. Kind regards.",
              "Answer the scary one first. It only gets scarier."],
    "Outlook": ["Email. A to-do list written by your enemies."],
    "Linear": ["Linear. Moving tickets so it feels like progress. Sometimes it even is.",
               "Log it or it did not happen. Like your gym membership.",
               "SAL after SAL. The pipeline is a casino and the chips are your dignity. Keep betting.",
               "Status: In Conversation. Mostly with yourself."],
    "YouTube": ["YouTube. 'Just one video.' Sure. And I am a hedge fund.",
                "Is this research or are you rotting? Be honest."],
    "X": ["X. Doomscrolling with extra steps.", "Post or leave. Lurkers die broke."],
    "Reddit": ["Reddit. Strangers being confidently wrong. You fit right in."],
    "Instagram": ["Instagram. Other people's fake lives, your real hours."],
    "Steam": ["Steam. On the clock. Bold. Stupid. Bold."],
    "Netflix": ["Netflix. Just clock out, you coward."],
    "File Explorer": ["Digging through Downloads like it is a crime scene."],
    "Word": ["Word. The blank page is not scared of you. Change that."],
    "Terminal": ["A terminal. One wrong command from a very educational evening."],
    "Spotify": ["Picking a playlist is not work. Thirty seconds, then type."],
    "Notion": ["Notion. Organising the work so you do not have to do it. I see you."],
})

# name -> (label, one-line pitch, lines, app lines, level titles)
PERSONAS = {
    "classic": ("Classic Sprocket", "Wholesome, wobbly, quietly proud of you.",
                LINES, APP_LINES, LEVEL_TITLES),
    "degen": ("Degen Sprocket", "Crude, dark, and somehow still rooting for you.",
              DEGEN_LINES, DEGEN_APP_LINES, DEGEN_LEVEL_TITLES),
}
PERSONA = "classic"


def set_persona(name):
    """Swap which Sprocket is talking. Unknown names fall back to classic."""
    global PERSONA, LINES, APP_LINES, LEVEL_TITLES
    if name not in PERSONAS:
        name = "classic"
    PERSONA = name
    _label, _pitch, LINES, APP_LINES, LEVEL_TITLES = PERSONAS[name]
    return name


def persona_from_args(argv):
    """--classic, --degen or --persona=name on the command line skips the launch picker."""
    for a in argv[1:]:
        a = a.lower()
        if a.startswith("--persona="):
            a = "--" + a.split("=", 1)[1]
        if a.startswith("--") and a[2:] in PERSONAS:
            return a[2:]
    return None


# ----------------------------------------------------------------------------
# Small helpers
# ----------------------------------------------------------------------------
def fmt_hms(sec):
    sec = int(sec)
    return "%02d:%02d:%02d" % (sec // 3600, (sec % 3600) // 60, sec % 60)


def fmt_short(sec):
    sec = int(sec)
    h, m = sec // 3600, (sec % 3600) // 60
    if h:
        return "%dh %02dm" % (h, m)
    if m:
        return "%dm" % m
    return "%ds" % sec


def level_for(xp):
    return int(math.sqrt(max(xp, 0) / 50.0)) + 1


def level_floor(level):
    return 50.0 * (level - 1) ** 2


def level_title(level):
    return LEVEL_TITLES[min(level, len(LEVEL_TITLES)) - 1]


def resolve_app(exe, title):
    """Turn (process name, window title) into a display name. None = ignore."""
    stem = (exe or "").replace("\\", "/").rsplit("/", 1)[-1].lower()
    if stem.endswith(".exe"):
        stem = stem[:-4]
    title = title or ""
    low = title.lower()
    if title == APP_TITLE or low.startswith(APP_TITLE.lower() + " "):
        return None                       # looking at the clock itself
    if exe and exe.startswith("="):
        return exe[1:31] or "Desktop"     # macOS/Linux probe already knows the display name
    if stem in ("lockapp", "logonui", "loginwindow", "screensaverengine"):
        return "__idle__"
    if stem in BROWSERS:
        if MEET_TITLE.search(low):
            return "Google Meet"
        for key, name in SITES:
            if key in low:
                return name
        return BROWSERS[stem]
    if stem in EXE_NAMES:
        return EXE_NAMES[stem]
    if stem in ("applicationframehost", ""):
        tail = title.split(" - ")[-1].strip()
        return tail[:30] if tail else "Desktop"
    if stem in ("python", "pythonw"):
        return title[:30] if title else "Python"
    return stem[:1].upper() + stem[1:30]


# ----------------------------------------------------------------------------
# Windows probes (foreground window, idle time). Safe no-ops elsewhere.
# ----------------------------------------------------------------------------
IS_WIN = sys.platform == "win32"
if IS_WIN:
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    _kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.GetTickCount.restype = wintypes.DWORD

    class _LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

    _user32.GetLastInputInfo.argtypes = [ctypes.POINTER(_LASTINPUTINFO)]


# ----------------------------------------------------------------------------
# macOS and Linux probes. They shell out, so a background thread does the asking
# and the UI only ever reads the last answer.
# ----------------------------------------------------------------------------
IS_MAC = sys.platform == "darwin"
IS_LINUX = not IS_WIN and not IS_MAC

# bundle id -> browser key in BROWSERS, and how to ask it for the front tab
MAC_BROWSERS = {
    "com.google.chrome": ("chrome", "chromium"), "com.microsoft.edgemac": ("msedge", "chromium"),
    "com.brave.browser": ("brave", "chromium"), "com.vivaldi.vivaldi": ("vivaldi", "chromium"),
    "com.operasoftware.opera": ("opera", "chromium"), "company.thebrowser.browser": ("arc", "chromium"),
    "com.apple.safari": ("safari", "safari"), "org.mozilla.firefox": ("firefox", None),
}
MAC_APPS = {
    "com.microsoft.vscode": "VS Code", "com.todesktop.230313mzl4w4u92": "Cursor",
    "com.microsoft.word": "Word", "com.microsoft.excel": "Excel", "com.microsoft.powerpoint": "PowerPoint",
    "com.microsoft.outlook": "Outlook", "com.apple.terminal": "Terminal", "com.googlecode.iterm2": "Terminal",
    "ru.keepcoder.telegram": "Telegram", "org.telegram.desktop": "Telegram",
    "com.tencent.xinwechat": "WeChat", "jp.naver.line.mac": "LINE", "com.tinyspeck.slackmacgap": "Slack",
    "com.hnc.discord": "Discord", "com.spotify.client": "Spotify", "md.obsidian": "Obsidian",
    "us.zoom.xos": "Zoom", "com.microsoft.teams2": "Teams", "com.microsoft.teams": "Teams",
    "com.valvesoftware.steam": "Steam", "com.anthropic.claudefordesktop": "Claude",
    "com.openai.chat": "ChatGPT", "net.whatsapp.whatsapp": "WhatsApp",
    "com.cisco.webexmeetingsapp": "Webex", "org.whispersystems.signal-desktop": "Signal",
    "com.adobe.acrobat.pro": "Acrobat", "com.adobe.reader": "Acrobat", "notion.id": "Notion",
    "com.linear": "Linear", "com.figma.desktop": "Figma", "com.apple.mail": "Mail",
    "com.apple.mobilesms": "Messages", "com.apple.finder": "Finder", "com.apple.notes": "Notes",
}
MAC_IDLE = {"com.apple.loginwindow", "com.apple.screensaver.engine"}

# X11 window class -> browser key, or "=Display name"
LINUX_CLASSES = {
    "google-chrome": "chrome", "chromium": "chrome", "chromium-browser": "chrome",
    "firefox": "firefox", "firefox-esr": "firefox", "navigator": "firefox",
    "brave-browser": "brave", "microsoft-edge": "msedge", "opera": "opera", "vivaldi-stable": "vivaldi",
    "code": "=VS Code", "code-oss": "=VS Code", "vscodium": "=VS Code", "cursor": "=Cursor",
    "gnome-terminal-server": "=Terminal", "konsole": "=Terminal", "xterm": "=Terminal",
    "kitty": "=Terminal", "alacritty": "=Terminal", "tilix": "=Terminal",
    "xfce4-terminal": "=Terminal", "org.wezfurlong.wezterm": "=Terminal",
    "telegramdesktop": "=Telegram", "telegram-desktop": "=Telegram", "slack": "=Slack",
    "discord": "=Discord", "spotify": "=Spotify", "obsidian": "=Obsidian", "zoom": "=Zoom",
    "steam": "=Steam", "signal": "=Signal", "thunderbird": "=Thunderbird", "claude": "=Claude",
    "org.gnome.nautilus": "=Files", "nautilus": "=Files", "dolphin": "=Files",
    "thunar": "=Files", "nemo": "=Files",
}

_MAC_FRONT_SCRIPT = (
    'tell application "System Events"\n'
    'set p to first application process whose frontmost is true\n'
    'set b to ""\n'
    'try\n'
    'set b to bundle identifier of p\n'
    'end try\n'
    'return (name of p) & linefeed & b & linefeed & (unix id of p)\n'
    'end tell')


def _run(cmd, timeout=4):
    """Run a helper command, return its text. Empty string on any kind of failure."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL)
        return r.stdout if r.returncode == 0 else ""
    except Exception:
        return ""


class _Watcher(threading.Thread):
    """Polls the focused app about once a second on macOS and Linux."""

    def __init__(self):
        threading.Thread.__init__(self, daemon=True)
        self.fg = ("", "")
        self.meeting = False
        self.blocked = {}                 # helper -> monotonic time before which we don't retry it
        self.browsers = {}                # macOS browsers seen in front (so they are installed)
        self.has_xprop = bool(shutil.which("xprop"))

    def ok(self, key):
        return time.monotonic() >= self.blocked.get(key, 0.0)

    def block(self, key, sec=60.0):
        self.blocked[key] = time.monotonic() + sec

    def run(self):
        n = 0
        while True:
            try:
                self.fg = self.mac_front() if IS_MAC else self.x_front()
                if n % 6 == 0:
                    self.meeting = self.mac_meeting() if IS_MAC else self.x_meeting()
            except Exception:
                pass
            n += 1
            time.sleep(1.0)

    # -- macOS --------------------------------------------------------------
    def mac_front(self):
        name = bid = ""
        pid = 0
        asn = _run(["lsappinfo", "front"]).strip()
        if asn:                           # no permission prompt needed for this route
            out = _run(["lsappinfo", "info", "-only", "name", "-only", "bundleID", "-only", "pid", asn])
            m = re.search(r'"(?:LSDisplayName|name)"\s*=\s*"([^"]*)"', out, re.I)
            name = m.group(1) if m else ""
            m = re.search(r'"(?:CFBundleIdentifier|bundleID)"\s*=\s*"([^"]*)"', out, re.I)
            bid = m.group(1) if m else ""
            m = re.search(r'"?pid"?\s*=\s*(\d+)', out, re.I)
            pid = int(m.group(1)) if m else 0
            if not name and not bid:
                out = _run(["lsappinfo", "info", asn])
                m = re.search(r'^\s*"([^"]+)"', out)
                name = m.group(1) if m else ""
                m = re.search(r'bundleID\s*=\s*"([^"]*)"', out, re.I)
                bid = m.group(1) if m else ""
                m = re.search(r'\bpid\s*=\s*(\d+)', out, re.I)
                pid = int(m.group(1)) if m else 0
        if not name and not bid and self.ok("sysevents"):
            parts = _run(["osascript", "-e", _MAC_FRONT_SCRIPT]).strip().split("\n")
            if len(parts) >= 3:
                name, bid = parts[0].strip(), parts[1].strip()
                pid = int(parts[2]) if parts[2].strip().isdigit() else 0
            else:
                self.block("sysevents")
        if pid and pid == os.getpid():
            return ("", APP_TITLE)
        low = bid.lower()
        if low in MAC_IDLE or name.lower() in ("loginwindow", "screensaverengine"):
            return ("loginwindow", "")
        if low in MAC_BROWSERS:
            key, kind = MAC_BROWSERS[low]
            self.browsers[low] = bid
            return (key, self.mac_tabs(bid, kind, front=True))
        if low in MAC_APPS:
            return ("=" + MAC_APPS[low], "")
        return ("=" + name if name else "", "")

    def mac_tabs(self, bid, kind, front):
        """Front tab (title - URL) of a browser, or every tab. '' if it won't say."""
        if not kind or not self.ok(bid):
            return ""
        app = 'application id "%s"' % bid.replace('"', "")
        if kind == "safari":
            what = ("(name of front document) & linefeed & (URL of front document)" if front
                    else "(name of every document) & (URL of every document)")
        else:
            what = ("(title of active tab of front window) & linefeed & (URL of active tab of front window)"
                    if front else "(title of every tab of every window) & (URL of every tab of every window)")
        out = _run(["osascript", "-e", 'if %s is running then' % app,
                    "-e", 'tell %s to return %s' % (app, what), "-e", "end if"]).strip()
        if not out:
            if front:
                self.block(bid, 20.0)     # no window open, or permission not given yet
            return ""
        return " - ".join(out.split("\n")) if front else out

    def mac_meeting(self):
        if _run(["pgrep", "-x", "CptHost"]).strip():     # Zoom's in-call helper process
            return True
        for low, bid in list(self.browsers.items()):
            if MEET_TITLE.search(self.mac_tabs(bid, MAC_BROWSERS[low][1], front=False)):
                return True
        return False

    # -- Linux (X11) --------------------------------------------------------
    @staticmethod
    def _xname(out):
        for prop in ("_NET_WM_NAME", "WM_NAME"):
            m = re.search(r'^%s\([^)]*\) = "(.*)"\s*$' % prop, out, re.M)
            if m:
                return m.group(1).replace('\\"', '"')
        return ""

    def x_front(self):
        if not self.has_xprop:
            return ("", "")
        m = re.search(r"#\s*(0x[0-9a-fA-F]+)", _run(["xprop", "-root", "_NET_ACTIVE_WINDOW"]))
        if not m or int(m.group(1), 16) == 0:
            return ("", "")
        out = _run(["xprop", "-id", m.group(1), "WM_CLASS", "_NET_WM_NAME", "WM_NAME"])
        title = self._xname(out)
        cm = re.search(r'^WM_CLASS\([^)]*\) = "([^"]*)"(?:, "([^"]*)")?', out, re.M)
        inst, cls = (cm.group(1) or "", cm.group(2) or "") if cm else ("", "")
        for c in (cls.lower(), inst.lower()):
            if c in LINUX_CLASSES:
                return (LINUX_CLASSES[c], title)
        shown = cls or inst
        return ("=" + shown[:1].upper() + shown[1:] if shown else "", title)

    def x_meeting(self):
        if not self.has_xprop:
            return False
        ids = re.findall(r"0x[0-9a-fA-F]+", _run(["xprop", "-root", "_NET_CLIENT_LIST"]))
        for wid in ids[:40]:
            name = self._xname(_run(["xprop", "-id", wid, "_NET_WM_NAME", "WM_NAME"]))
            if name and MEET_TITLE.search(name) and not name.startswith(APP_TITLE):
                return True
        return False


_watcher = None


def _watch():
    global _watcher
    if _watcher is None:
        _watcher = _Watcher()
        _watcher.start()
    return _watcher


def probe_note():
    """A one-line warning when this desktop will not tell us which app is in front."""
    if IS_LINUX and (not shutil.which("xprop") or os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland"):
        return ("I cannot see app names on this desktop (Wayland, or xprop is missing). "
                "Your hours still count. Everything just shows as Desktop.")
    return None


_idle_fn = None


def _other_idle_seconds():
    """Seconds since the last key or mouse input on macOS (CoreGraphics) or X11 (XScreenSaver)."""
    global _idle_fn
    if _idle_fn is None:
        _idle_fn = lambda: 0.0
        try:
            if IS_MAC:
                cg = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
                f = cg.CGEventSourceSecondsSinceLastEventType
                f.restype, f.argtypes = ctypes.c_double, [ctypes.c_int32, ctypes.c_uint32]
                _idle_fn = lambda: max(0.0, float(f(1, 0xFFFFFFFF)))   # HID state, any input event
            else:
                from ctypes.util import find_library

                class _XSSInfo(ctypes.Structure):
                    _fields_ = [("window", ctypes.c_ulong), ("state", ctypes.c_int), ("kind", ctypes.c_int),
                                ("til_or_since", ctypes.c_ulong), ("idle", ctypes.c_ulong),
                                ("eventMask", ctypes.c_ulong)]
                x11 = ctypes.CDLL(find_library("X11") or "libX11.so.6")
                xss = ctypes.CDLL(find_library("Xss") or "libXss.so.1")
                x11.XOpenDisplay.restype, x11.XOpenDisplay.argtypes = ctypes.c_void_p, [ctypes.c_char_p]
                x11.XDefaultRootWindow.restype = ctypes.c_ulong
                x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
                xss.XScreenSaverAllocInfo.restype = ctypes.POINTER(_XSSInfo)
                xss.XScreenSaverQueryInfo.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(_XSSInfo)]
                dpy = x11.XOpenDisplay(None)
                if dpy:
                    root, info = x11.XDefaultRootWindow(dpy), xss.XScreenSaverAllocInfo()

                    def _q():
                        return info.contents.idle / 1000.0 if xss.XScreenSaverQueryInfo(dpy, root, info) else 0.0
                    _idle_fn = _q
        except Exception:
            _idle_fn = lambda: 0.0
    try:
        return _idle_fn()
    except Exception:
        return 0.0


def get_foreground():
    """Return (exe path, window title) of the focused window."""
    if not IS_WIN:
        return _watch().fg
    try:
        hwnd = _user32.GetForegroundWindow()
        if not hwnd:
            return ("", "")
        n = _user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        _user32.GetWindowTextW(hwnd, buf, n + 1)
        title = buf.value
        pid = wintypes.DWORD(0)
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        exe = ""
        h = _kernel32.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
        if h:
            try:
                pbuf = ctypes.create_unicode_buffer(1024)
                size = wintypes.DWORD(1024)
                if _kernel32.QueryFullProcessImageNameW(h, 0, pbuf, ctypes.byref(size)):
                    exe = pbuf.value
            finally:
                _kernel32.CloseHandle(h)
        return (exe, title)
    except Exception:
        return ("", "")


def any_meeting_window():
    """True if any visible window (not just the focused one) is showing a call."""
    if not IS_WIN:
        return _watch().meeting
    found = []
    try:
        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def cb(hwnd, _l):
            if _user32.IsWindowVisible(hwnd):
                n = _user32.GetWindowTextLengthW(hwnd)
                if 4 <= n < 300:
                    buf = ctypes.create_unicode_buffer(n + 1)
                    _user32.GetWindowTextW(hwnd, buf, n + 1)
                    if MEET_TITLE.search(buf.value) and not buf.value.startswith(APP_TITLE):
                        found.append(1)
                        return False
            return True
        _user32.EnumWindows(cb, 0)
    except Exception:
        pass
    return bool(found)


def get_idle_seconds():
    if not IS_WIN:
        return _other_idle_seconds()
    try:
        info = _LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if not _user32.GetLastInputInfo(ctypes.byref(info)):
            return 0.0
        return ((_kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0
    except Exception:
        return 0.0


# Audio meter: Windows' own output peak level (what the volume mixer shows), via raw COM.
class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]


class AudioMeter:
    """Peak level 0..1 of the default speakers. Returns None if it can't be read."""
    def __init__(self):
        self.meter = None
        self.retry_at = 0.0
        self.com_ok = False

    def _vcall(self, obj, idx, *argtypes):
        vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        fn = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *argtypes)(vtbl[idx])
        return lambda *a: fn(obj, *a)

    def _open(self):
        ole = ctypes.oledll.ole32
        if not self.com_ok:
            try:
                ole.CoInitialize(None)
            except OSError:
                pass                                   # already initialised on this thread
            self.com_ok = True

        def guid(s):
            g = _GUID()
            ole.CLSIDFromString(ctypes.c_wchar_p(s), ctypes.byref(g))
            return g
        clsid = guid("{BCDE0395-E52F-467C-8E3D-C4579291692E}")   # MMDeviceEnumerator
        iid_en = guid("{A95664D2-9614-4F35-A746-DE8DB63617E6}")  # IMMDeviceEnumerator
        iid_me = guid("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")  # IAudioMeterInformation
        en = ctypes.c_void_p()
        ole.CoCreateInstance(ctypes.byref(clsid), None, 23, ctypes.byref(iid_en), ctypes.byref(en))
        dev = ctypes.c_void_p()
        self._vcall(en, 4, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(
            0, 1, ctypes.byref(dev))                   # eRender, eMultimedia
        meter = ctypes.c_void_p()
        self._vcall(dev, 3, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p,
                    ctypes.POINTER(ctypes.c_void_p))(ctypes.byref(iid_me), 23, None, ctypes.byref(meter))
        self.meter = meter
        self.get_peak = self._vcall(meter, 3, ctypes.POINTER(ctypes.c_float))

    def peak(self):
        if not IS_WIN:
            return None
        now = time.monotonic()
        try:
            if self.meter is None:
                if now < self.retry_at:
                    return None
                self._open()
            v = ctypes.c_float()
            self.get_peak(ctypes.byref(v))
            return max(0.0, min(1.0, v.value))
        except Exception:
            self.meter = None                          # device changed or unavailable; retry later
            self.retry_at = now + 5.0
            return None


# ----------------------------------------------------------------------------
# Storage
# ----------------------------------------------------------------------------
def load_data(path=DATA_FILE):
    data = {"version": 1, "goal_hours": DEFAULT_GOAL_HOURS, "week_goal_hours": DEFAULT_WEEK_GOAL_HOURS,
            "day_goal_hours": DEFAULT_DAY_GOAL_HOURS, "xp": 0.0, "badges": {},
            "cat_override": {}, "sessions": [], "active": None,
            "mini": False, "mini_pos": None, "persona": "classic"}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data.update(json.load(f))
    except (OSError, ValueError):
        pass
    return data


def save_data(data, path=DATA_FILE):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


# ----------------------------------------------------------------------------
# Engine: all the tracking and game logic, no UI
# ----------------------------------------------------------------------------
class Engine:
    def __init__(self, data, rng=None):
        self.d = data
        self.rng = rng or random.Random()
        self.s = None                    # active session
        self.events = []                 # (kind, text) waiting for the UI
        self._reset_run()
        if self.d.get("active"):         # app closed without clocking out
            s = self.d["active"]
            s["end"] = s.get("last_seen", s["start"])
            s["recovered"] = True
            self.d["sessions"].append(s)
            self.d["active"] = None

    # -- categories ---------------------------------------------------------
    def category(self, app):
        o = self.d["cat_override"].get(app)
        if o in CAT_ORDER:
            return o
        for cat, names in DEFAULT_CATS.items():
            if app in names:
                return cat
        return NEUTRAL

    def cycle_category(self, app):
        nxt = CAT_ORDER[(CAT_ORDER.index(self.category(app)) + 1) % 3]
        self.d["cat_override"][app] = nxt
        return nxt

    # -- totals -------------------------------------------------------------
    def _all_sessions(self):
        return self.d["sessions"] + ([self.s] if self.s else [])

    def day_sessions(self, day):
        key = day.isoformat()
        return [s for s in self._all_sessions() if s["start"][:10] == key]

    def day_active(self, day):
        # clocked time counts toward the day, idle included (AI running while away)
        return sum(s["clocked_sec"] for s in self.day_sessions(day))

    def week_total(self, day, before_day=False):
        """Clocked seconds from Monday of day's week up to day (or up to the day before)."""
        mon = day - timedelta(days=day.weekday())
        lo, hi = mon.isoformat(), day.isoformat()
        return sum(s["clocked_sec"] for s in self._all_sessions()
                   if lo <= s["start"][:10] and (s["start"][:10] < hi if before_day else s["start"][:10] <= hi))

    def day_target(self, day):
        """Today's target: the fixed daily goal if one is set in Settings, otherwise the
        hours still needed this week spread evenly over today and the days left."""
        fixed = self.d.get("day_goal_hours") or 0
        if fixed > 0:
            return fixed * 3600.0
        left = max(0.0, self.d.get("week_goal_hours", DEFAULT_WEEK_GOAL_HOURS) * 3600
                   - self.week_total(day, before_day=True))
        return left / (7 - day.weekday())

    def day_apps(self, day):
        out = {}
        for s in self.day_sessions(day):
            for app, sec in s["apps"].items():
                out[app] = out.get(app, 0) + sec
        return out

    def streak(self, today):
        need = MIN_STREAK_DAY_MIN * 60
        per_day = {}
        for s in self._all_sessions():
            per_day[s["start"][:10]] = per_day.get(s["start"][:10], 0) + s["clocked_sec"]
        d = today
        if per_day.get(d.isoformat(), 0) < need:
            d -= timedelta(days=1)       # today not earned yet, streak still alive
        n = 0
        while per_day.get(d.isoformat(), 0) >= need:
            n += 1
            d -= timedelta(days=1)
        return n

    def level(self):
        return level_for(self.d["xp"])

    # -- messages -----------------------------------------------------------
    def _reset_run(self):
        self.last_app = None
        self.run_sec = 0.0
        self.focus_streak = 0.0
        self.distract_run = 0.0
        self.idle_run = 0.0
        self.idle_start = None
        self.idle_ai = False
        self.fired = set()
        self.switch_times = deque()
        self.recent = deque(maxlen=60)
        self.since_msg = 0.0
        self.next_ambient = 200.0
        self.loot_acc = 0.0
        self.in_meeting = False
        self.meet_sec = 0.0
        self.meet_quiet = 0.0
        self.arrive_pending = False
        self.combo = 0
        self.since_save = 0.0
        self.goal_done_day = None

    def _say(self, kind, **kw):
        s = self.s or {}
        top = "nothing yet"
        if s.get("apps"):
            top = max(s["apps"], key=s["apps"].get)
        lvl = self.level()
        ctx = {"app": self.last_app or "that", "mins": 0, "streak": 0, "level": lvl,
               "title": level_title(lvl), "top": top, "pct": 0}
        ctx.update(kw)
        self._emit(kind, [t.format(**ctx) for t in LINES[kind]])

    def _emit(self, kind, options):
        fresh = [t for t in options if t not in self.recent] or options
        text = self.rng.choice(fresh)
        self.recent.append(text)
        self.events.append((kind, text))
        self.since_msg = 0.0

    def _award_badge(self, bid, now):
        if bid in self.d["badges"]:
            return
        self.d["badges"][bid] = now.isoformat(timespec="seconds")
        name = next(b[1] for b in BADGES if b[0] == bid)
        self._say("badge", app=name)

    def _add_xp(self, amount):
        before = self.level()
        self.d["xp"] += amount
        if self.s is not None:
            self.s["xp"] += amount
        if self.level() > before:
            self._say("level_up")

    # -- clock in / out -----------------------------------------------------
    def clock_in(self, now):
        if self.s:
            return
        self._reset_run()
        self.s = {"start": now.isoformat(timespec="seconds"), "end": None,
                  "last_seen": now.isoformat(timespec="seconds"),
                  "clocked_sec": 0.0, "active_sec": 0.0, "idle_sec": 0.0,
                  "focus_sec": 0.0, "neutral_sec": 0.0, "distraction_sec": 0.0,
                  "apps": {}, "xp": 0.0, "best_focus_streak_sec": 0.0, "switches": 0,
                  "paused_sec": 0.0}
        self.d["active"] = self.s
        if self.day_active(now.date()) >= self.day_target(now.date()):
            self.goal_done_day = now.date()
        wk_goal = self.d.get("week_goal_hours", DEFAULT_WEEK_GOAL_HOURS) * 3600
        if self.week_total(now.date()) >= wk_goal:
            self.week_done = now.date() - timedelta(days=now.date().weekday())
        if now.hour < 11:
            self._say("clock_in_morning")
        elif now.hour >= 21:
            self._say("clock_in_night")
        else:
            self._say("clock_in_day")
        self._award_badge("first_punch", now)
        if now.hour < 8:
            self._award_badge("early_bird", now)

    def add_paused(self, dt, now):
        """Time on pause: logged for the export, never counted as clocked."""
        if self.s and dt > 0:
            self.s["paused_sec"] = self.s.get("paused_sec", 0.0) + dt
            self.s["last_seen"] = now.isoformat(timespec="seconds")

    def say(self, kind):
        self._say(kind)

    def clock_out(self, now):
        s = self.s
        if not s:
            return None
        s["end"] = now.isoformat(timespec="seconds")
        mins = int(s["active_sec"] // 60)
        pct = int(round(100 * s["focus_sec"] / s["active_sec"])) if s["active_sec"] else 0
        if s["clocked_sec"] < 120:
            self._say("clock_out_short")
        elif pct >= 60:
            self._say("clock_out_good", mins=mins, pct=pct)
        else:
            self._say("clock_out_meh", mins=mins, pct=pct)
        if s["active_sec"] >= 3600 and s["distraction_sec"] < 0.05 * s["active_sec"]:
            self._award_badge("clean_sheet", now)
        self.d["sessions"].append(s)
        self.d["active"] = None
        self.s = None
        self._check_long_badges(now)
        return s

    def _check_long_badges(self, now):
        st = self.streak(now.date())
        for n in (3, 7, 30):
            if st >= n:
                self._award_badge("streak_%d" % n, now)
        if self.day_active(now.date()) >= 8 * 3600:
            self._award_badge("marathon", now)
        if sum(x["clocked_sec"] for x in self._all_sessions()) >= 100 * 3600:
            self._award_badge("centurion", now)
        if self.level() >= 5:
            self._award_badge("level_5", now)
        if self.level() >= 10:
            self._award_badge("level_10", now)

    # -- the once-a-second tick --------------------------------------------
    def tick(self, dt, app, idle_sec, now):
        """dt seconds passed with `app` focused. Returns queued (kind, text)."""
        s = self.s
        if s and dt > 0:
            self._tick(s, dt, app, idle_sec, now)
        out, self.events = self.events, []
        return out

    def _tick(self, s, dt, app, idle_sec, now):
        s["clocked_sec"] += dt
        s["last_seen"] = now.isoformat(timespec="seconds")
        self.since_msg += dt
        self.since_save += dt

        if self.in_meeting:
            if self.meet_sec < 45 and "meet_hi" not in self.fired and self.since_msg > 8:
                self.fired.add("meet_hi")
                self._say("meeting_start")
            self.meet_sec += dt
            self.meet_quiet = 0.0
            s["meeting_sec"] = s.get("meeting_sec", 0.0) + dt
        elif self.meet_sec > 0:
            self.meet_quiet += dt
            if self.meet_quiet > 90:
                if self.meet_sec >= 300:
                    self._say("meeting_end", mins=int(self.meet_sec // 60))
                self.meet_sec = 0.0
                self.fired.discard("meet_hi")

        if app == "__idle__" or idle_sec >= IDLE_AFTER_SEC:
            if self.idle_run == 0.0:
                self.idle_start = now - timedelta(seconds=dt)
                self.idle_ai = self.last_app in AI_APPS
            s["idle_sec"] += dt
            if self.idle_ai:
                s["ai_sec"] = s.get("ai_sec", 0.0) + dt
            self.idle_run += dt
            if self.idle_ai and self.idle_run >= 150 and "ai_smoke" not in self.fired:
                self.fired.add("ai_smoke")
                self._say("ai_smoke")
            if self.idle_run > 300:
                self.focus_streak = 0.0
                self.fired = {f for f in self.fired if not f.startswith("focus")}
            return
        if self.idle_run >= 60 and self.idle_start:
            self.log_gap(s, self.idle_start, self.idle_run, "ai_run" if self.idle_ai else "idle")
        if self.idle_ai and self.idle_run > 120:
            self._say("ai_back", mins=int((self.idle_run + IDLE_AFTER_SEC) // 60))
        elif self.idle_run > 300:
            self._say("idle_back", mins=int((self.idle_run + IDLE_AFTER_SEC) // 60))
        self.idle_run = 0.0
        self.fired.discard("ai_smoke")

        if app is None:
            app = self.last_app or "Desktop"
        cat = self.category(app)
        s["active_sec"] += dt
        s["apps"][app] = s["apps"].get(app, 0.0) + dt
        s[cat + "_sec"] += dt

        if app != self.last_app:
            if self.last_app is not None:
                s["switches"] += 1
                self.switch_times.append(s["clocked_sec"])
            self.last_app = app
            self.run_sec = 0.0
            self.arrive_pending = True
            self.fired.discard("married")
        self.run_sec += dt
        while self.switch_times and s["clocked_sec"] - self.switch_times[0] > 300:
            self.switch_times.popleft()

        if cat == FOCUS:
            self._add_xp(dt / 60.0)
            self.focus_streak += dt
            self.loot_acc += dt
            while self.loot_acc >= 60:              # every focus minute rolls the loot dice
                self.loot_acc -= 60
                roll = self.rng.random()
                if roll < 0.004:
                    amt = self.rng.choice([100, 150, 200])
                    self._say("mega", mins=amt)
                    self._add_xp(amt)
                elif roll < 0.03:
                    amt = self.rng.choice([5, 8, 10, 15, 20, 25, 40])
                    self._say("jackpot", mins=amt)
                    self._add_xp(amt)
            c = int(self.focus_streak // 600)       # combo every 10 focus minutes
            if c > self.combo and c >= 1:
                self.combo = c
                if c not in (3, 5, 9, 12) and self.since_msg > 30 and not self.in_meeting:   # milestones already talk then
                    self._say("combo", streak=c, mins=c * 10, level=c * 2)
                self._add_xp(c * 2)
            self.distract_run = 0.0
            self.fired = {f for f in self.fired if not f.startswith("distract")}
        elif cat == NEUTRAL:
            self._add_xp(dt / 120.0)
        else:
            self.distract_run += dt
            if self.distract_run > 60:
                self.focus_streak = 0.0
                self.combo = 0
                self.fired = {f for f in self.fired if not f.startswith("focus")}
        s["best_focus_streak_sec"] = max(s["best_focus_streak_sec"], self.focus_streak)

        # focus milestones (minutes, line key, bonus XP)
        for mins, key, bonus in ((25, "focus_25", 10), (50, "focus_50", 25),
                                 (90, "focus_90", 50), (120, "focus_90", 75)):
            tag = "focus%d" % mins
            if self.focus_streak >= mins * 60 and tag not in self.fired:
                self.fired.add(tag)
                self._say(key, mins=mins)
                self._add_xp(bonus)
        if self.focus_streak >= 3600:
            self._award_badge("deep_dive", now)
        if self.focus_streak >= 7200:
            self._award_badge("iron_focus", now)

        for mins in (3, 10, 20):
            tag = "distract%d" % mins
            if self.distract_run >= mins * 60 and tag not in self.fired:
                self.fired.add(tag)
                self._say("distract_%d" % mins)

        if len(self.switch_times) >= 20:
            self._award_badge("tab_tornado", now)
        if len(self.switch_times) >= 12 and self.since_msg > 120 and "switching" not in self.fired:
            self.fired.add("switching")
            self._say("switching")
        if len(self.switch_times) < 6:
            self.fired.discard("switching")

        if self.run_sec >= 45 * 60 and "married" not in self.fired and self.since_msg > 120:
            self.fired.add("married")
            self._say("married", mins=int(self.run_sec // 60))

        today = now.date()
        if self.goal_done_day != today and self.day_active(today) >= max(self.day_target(today), 600):
            self.goal_done_day = today
            self._say("goal")
            self._add_xp(50)
            self._award_badge("goal_getter", now)
        monday = today - timedelta(days=today.weekday())
        if getattr(self, "week_done", None) != monday and \
                self.week_total(today) >= self.d.get("week_goal_hours", DEFAULT_WEEK_GOAL_HOURS) * 3600:
            self.week_done = monday
            self._say("week_goal", mins=self.d.get("week_goal_hours", DEFAULT_WEEK_GOAL_HOURS))
            self._add_xp(200)

        if now.hour >= 23 and "night" not in self.fired:
            self.fired.add("night")
            self._say("night")
            self._award_badge("night_owl", now)

        # ambient chatter every 5 to 10 quiet minutes
        if self.arrive_pending and self.run_sec >= 12:         # a word about what you just opened
            self.arrive_pending = False
            fresh = [x for x in APP_LINES.get(app, []) if x not in self.recent]
            if fresh and self.since_msg > 120 and not self.in_meeting and self.rng.random() < 0.7:
                self._emit("ambient", fresh)
        if self.since_msg >= self.next_ambient and not self.in_meeting:
            self.next_ambient = self.rng.uniform(200, 480)
            mine = [t for t in APP_LINES.get(app, []) if t not in self.recent]
            if mine and self.rng.random() < 0.6:
                self._emit("ambient", mine)
            else:
                self._say({FOCUS: "ambient_focus", NEUTRAL: "ambient_neutral",
                           DISTRACT: "ambient_distract"}[cat],
                          mins=int(self.focus_streak // 60))

        if self.since_save >= AUTOSAVE_EVERY_SEC:
            self.since_save = 0.0
            self._check_long_badges(now)
            self.events.append(("save", ""))

    # -- export -------------------------------------------------------------
    def session_row(self, s):
        act = s["active_sec"]
        top = max(s["apps"], key=s["apps"].get) if s["apps"] else ""
        r1 = lambda x: round(x / 60.0, 1)
        return {
            "date": s["start"][:10], "clock_in": s["start"][11:19],
            "clock_out": (s["end"] or "")[11:19],
            "clocked_min": r1(s["clocked_sec"]), "active_min": r1(act),
            "ai_run_min": r1(s.get("ai_sec", 0)), "meeting_min": r1(s.get("meeting_sec", 0)),
            "idle_min": r1(s["idle_sec"]), "paused_min": r1(s.get("paused_sec", 0)),
            "focus_min": r1(s["focus_sec"]),
            "neutral_min": r1(s["neutral_sec"]),
            "distraction_min": r1(s["distraction_sec"]),
            "focus_pct": round(100 * s["focus_sec"] / act) if act else 0,
            "top_app": top, "app_switches": s["switches"],
            "best_focus_streak_min": r1(s["best_focus_streak_sec"]),
            "xp": round(s["xp"], 1),
        }

    def log_gap(self, s, start, sec, kind):
        """Record a stretch with no input or a clock stall: when, how long, what kind."""
        if s is None:
            return
        s.setdefault("gaps", []).append({
            "start": start.isoformat(timespec="seconds"), "min": round(sec / 60.0, 1),
            "kind": kind, "last_app": self.last_app or ""})

    def export_csv(self, folder, now):
        os.makedirs(folder, exist_ok=True)
        stamp = now.strftime("%Y%m%d_%H%M%S")
        p1 = os.path.join(folder, "sessions_%s.csv" % stamp)
        p2 = os.path.join(folder, "app_usage_%s.csv" % stamp)
        rows = [self.session_row(s) for s in self._all_sessions()]
        with open(p1, "w", newline="", encoding="utf-8-sig") as f:
            cols = list(self.session_row({"start": "x" * 19, "end": None, "apps": {},
                        "clocked_sec": 0, "active_sec": 0, "idle_sec": 0, "focus_sec": 0,
                        "neutral_sec": 0, "distraction_sec": 0, "switches": 0,
                        "best_focus_streak_sec": 0, "xp": 0}).keys())
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            w.writerows(rows)
        with open(p2, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["date", "clock_in", "app", "category", "minutes"])
            for s in self._all_sessions():
                for app, sec in sorted(s["apps"].items(), key=lambda kv: -kv[1]):
                    w.writerow([s["start"][:10], s["start"][11:19], app,
                                self.category(app), round(sec / 60.0, 1)])
        p3 = os.path.join(folder, "gaps_%s.csv" % stamp)
        with open(p3, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["date", "clock_in", "gap_start", "minutes", "kind", "last_app"])
            for s in self._all_sessions():
                for g in s.get("gaps", []):
                    w.writerow([s["start"][:10], s["start"][11:19], g["start"][11:19],
                                g["min"], g["kind"], g["last_app"]])
        return p1, p2

    def summary_text(self, day):
        ss = self.day_sessions(day)
        act = sum(s["active_sec"] for s in ss)
        foc = sum(s["focus_sec"] for s in ss)
        dis = sum(s["distraction_sec"] for s in ss)
        lines = ["Punch Clock, %s" % day.strftime("%a %d %b %Y"),
                 "Sessions: %d" % len(ss),
                 "Clocked: %s (today's target %s)" % (fmt_short(sum(s["clocked_sec"] for s in ss)),
                                                      fmt_short(self.day_target(day))),
                 "Week: %s / %gh" % (fmt_short(self.week_total(day)),
                                     self.d.get("week_goal_hours", DEFAULT_WEEK_GOAL_HOURS)),
                 "Active: %s" % fmt_short(act),
                 "Focus: %s (%d%%)" % (fmt_short(foc), round(100 * foc / act) if act else 0),
                 "Distraction: %s" % fmt_short(dis),
                 "Level %d %s, %d XP, streak %d days"
                 % (self.level(), level_title(self.level()), self.d["xp"], self.streak(day)),
                 "", "Top apps:"]
        for app, sec in sorted(self.day_apps(day).items(), key=lambda kv: -kv[1])[:8]:
            lines.append("  %s: %s (%s)" % (app, fmt_short(sec), self.category(app)))
        return "\n".join(lines)


# ----------------------------------------------------------------------------
# UI
# ----------------------------------------------------------------------------
BG, PANEL, INK, DIM = "#16161d", "#22222d", "#f2efe6", "#8b8a99"
CAT_COLOR = {FOCUS: "#5fd38d", NEUTRAL: "#f2c14e", DISTRACT: "#ff6b6b"}
ACCENT = "#7c9cff"
# mini view background: a colour Windows makes see-through, macOS's own transparent colour,
# and plain dark on Linux, where Tk has no see-through windows
KEY = "#010203" if IS_WIN else ("systemTransparent" if IS_MAC else BG)
W = 310
MINI_SCALE = 0.62


def run_ui():
    import time
    import tkinter as tk
    from tkinter import messagebox, simpledialog

    if IS_WIN:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    data = load_data()

    def pick_persona(default):
        """Launch picker: which Sprocket shows up today. Enter or closing keeps the last one."""
        win = tk.Tk()
        win.title("%s: pick your %s" % (APP_TITLE, MASCOT))
        win.configure(bg=BG)
        win.resizable(False, False)
        font = "Segoe UI" if IS_WIN else "TkDefaultFont"
        choice = {"v": default}

        def choose(n):
            choice["v"] = n
            win.destroy()

        tk.Label(win, text="Which %s is clocking in?" % MASCOT, bg=BG, fg=INK,
                 font=(font, 13, "bold")).pack(padx=24, pady=(18, 2), anchor="w")
        tk.Label(win, text="Click one, or press its number. Enter keeps the highlighted one.",
                 bg=BG, fg=DIM, font=(font, 9)).pack(padx=24, pady=(0, 10), anchor="w")
        for i, n in enumerate(PERSONAS, 1):
            label, pitch = PERSONAS[n][0], PERSONAS[n][1]
            on = n == default
            card = tk.Frame(win, bg=ACCENT if on else PANEL, cursor="hand2")
            card.pack(padx=20, pady=5, fill="x")
            t1 = tk.Label(card, text="%d   %s%s" % (i, label, "   (last used)" if on else ""),
                          bg=card["bg"], fg="#10131a" if on else INK, font=(font, 11, "bold"),
                          anchor="w", cursor="hand2")
            t1.pack(padx=14, pady=(9, 0), fill="x")
            t2 = tk.Label(card, text=pitch, bg=card["bg"], fg="#10131a" if on else DIM,
                          font=(font, 9), anchor="w", cursor="hand2", width=46)
            t2.pack(padx=14, pady=(0, 10), fill="x")
            for wdg in (card, t1, t2):
                wdg.bind("<Button-1>", lambda _e, n=n: choose(n))
            win.bind(str(i), lambda _e, n=n: choose(n))
        tk.Label(win, text="Skip this with --classic or --degen. Right-click %s to switch later." % MASCOT,
                 bg=BG, fg=DIM, font=(font, 8)).pack(padx=24, pady=(6, 14), anchor="w")
        win.bind("<Return>", lambda _e: choose(default))
        win.bind("<Escape>", lambda _e: choose(default))
        win.protocol("WM_DELETE_WINDOW", lambda: choose(default))
        win.update_idletasks()
        x = (win.winfo_screenwidth() - win.winfo_width()) // 2
        y = (win.winfo_screenheight() - win.winfo_height()) // 3
        win.geometry("+%d+%d" % (max(x, 0), max(y, 0)))
        win.attributes("-topmost", True)
        win.lift()
        win.focus_force()
        win.mainloop()
        return choice["v"]

    last = data.get("persona", "classic")
    if last not in PERSONAS:
        last = "classic"
    data["persona"] = set_persona(persona_from_args(sys.argv) or pick_persona(last))
    eng = Engine(data)
    save_data(data)

    root = tk.Tk()
    root.title(APP_TITLE)
    root.configure(bg=BG)
    root.attributes("-topmost", True)
    root.resizable(False, False)
    if IS_MAC:
        try:
            root.tk.call("tk", "scaling", 96 / 72.0)   # same point sizes as Windows
        except tk.TclError:
            pass
    F = "Segoe UI"
    if not IS_WIN:
        from tkinter import font as tkfont
        have = set(tkfont.families(root))
        F = next((f for f in ("Segoe UI", "Helvetica Neue", "Ubuntu", "Cantarell", "Noto Sans",
                              "DejaVu Sans", "Helvetica") if f in have), F)

    if IS_MAC:
        class Btn(tk.Label):
            """macOS buttons ignore colours, so a clickable label stands in for tk.Button there."""

            def __init__(self, master=None, command=None, **kw):
                kw.pop("activebackground", None)
                kw.pop("activeforeground", None)
                tk.Label.__init__(self, master, **kw)
                self._cmd = command
                self.bind("<ButtonRelease-1>", lambda _e: self.invoke())

            def invoke(self):
                if self._cmd:
                    self._cmd()

            def configure(self, cnf=None, **kw):
                if "command" in kw:
                    self._cmd = kw.pop("command")
                kw.pop("activebackground", None)
                kw.pop("activeforeground", None)
                if cnf or kw:
                    return tk.Label.configure(self, cnf, **kw)
            config = configure
    else:
        Btn = tk.Button
    S = float(root.winfo_fpixels("1i")) / 96.0     # display scaling (1.0 = 100%)
    px = lambda n: int(round(n * S))

    PARTY = {"jackpot": 25, "mega": 60, "combo": 18, "level_up": 50, "goal": 60, "week_goal": 90,
             "badge": 40, "focus_25": 25, "focus_50": 35, "focus_90": 45, "ai_back": 15}
    state = {"scene": "sleep", "scene_t0": 0.0, "react": "", "react_until": 0.0, "fx": [], "spawn": {},
             "party_until": 0.0, "flash_until": 0.0, "blink_until": 0.0, "next_blink": 0.0,
             "trick_t0": 0.0, "last_frame": 0.0, "locked": False, "night": False,
             "meeting": False, "meet_seen": -1e9, "meet_hard": -1e9,
             "hue_kick": 0.0, "mbub_frame": 99, "mbub_on": False, "music": 0.0, "beat": 0, "beat_n": 0, "lvl_avg": 0.0, "lvl_fast": 0.0,
             "last_beat": 0.0, "notes": [], "party": 0, "parts": [], "trick": 0, "trick_kind": "",
             "last_tick": None, "mood": "sleep", "phase": 0.0, "blink": 0,
             "bubble": random.choice(LINES["sleeping"]), "flash": 0,
             "said_at": 0.0, "drag": None, "mini": False, "paused": False}

    # header
    head = tk.Frame(root, bg=BG)
    head.pack(fill="x", padx=px(14), pady=(px(8), 0))
    lbl_date = tk.Label(head, bg=BG, fg=DIM, font=(F, 9))
    lbl_date.pack(side="left")
    lbl_streak = tk.Label(head, bg=BG, fg="#ff9f43", font=(F, 9, "bold"))
    lbl_streak.pack(side="right")

    # mascot + bubble
    mrow = tk.Frame(root, bg=BG, height=px(108))
    mrow.pack(fill="x", padx=px(10), pady=(px(2), 0))
    mrow.pack_propagate(False)
    cv = tk.Canvas(mrow, width=px(104), height=px(104), bg=BG, highlightthickness=0)
    cv.pack(side="left")
    bubble = tk.Label(mrow, bg=PANEL, fg=INK, font=(F, 9), wraplength=px(138),
                      justify="left", anchor="w", padx=px(10), pady=px(6))
    bubble.pack(side="left", fill="both", expand=True, padx=px(4), pady=px(8))
    # mini-view chat bubble, drawn on a see-through canvas to Sprocket's left
    MBUB_W = px(240)
    mbub = tk.Canvas(mrow, width=MBUB_W, height=px(64), bg=BG, highlightthickness=0)
    # mini-view chip: time worked + pause, only packed in mini view
    mini_box = tk.Frame(mrow, bg=PANEL)
    mini_timer = tk.Label(mini_box, bg=PANEL, fg=INK, font=(F, 13, "bold"), text="00:00:00",
                          padx=px(8), pady=0)
    mini_timer.pack(side="top")
    mini_btn = Btn(mini_box, text="CLOCK IN", font=(F, 8, "bold"), bd=0, relief="flat",
                         fg="#10131a", bg=CAT_COLOR[FOCUS], activebackground="#f7d98a",
                         cursor="hand2", pady=0)
    mini_btn.pack(side="top", fill="x", padx=px(6), pady=(0, px(5)))
    body = tk.Frame(root, bg=BG)
    body.pack(fill="x")

    # big timer
    lbl_timer = tk.Label(body, bg=BG, fg=INK, font=(F, 30, "bold"), text="00:00:00")
    lbl_timer.pack(pady=0)
    lbl_now = tk.Label(body, bg=BG, fg=DIM, font=(F, 9))
    lbl_now.pack()

    def make_bar(color):
        c = tk.Canvas(body, width=px(W - 28), height=px(6), bg=PANEL, highlightthickness=0)
        c.pack(pady=(px(3), 0))
        c.create_rectangle(0, 0, 0, px(6), fill=color, width=0, tags="fill")
        return c

    def set_bar(c, frac):
        c.coords("fill", 0, 0, int(px(W - 28) * max(0.0, min(1.0, frac))), px(6))

    lbl_goal = tk.Label(body, bg=BG, fg=INK, font=(F, 9), cursor="hand2")
    lbl_goal.pack(pady=(px(5), 0))
    bar_goal = make_bar(CAT_COLOR[FOCUS])
    lbl_xp = tk.Label(body, bg=BG, fg=INK, font=(F, 9))
    lbl_xp.pack(pady=(px(5), 0))
    bar_xp = make_bar(ACCENT)

    brow = tk.Frame(body, bg=BG)
    brow.pack(fill="x", padx=px(14), pady=(px(9), px(6)))
    btn = Btn(brow, text="CLOCK IN", font=(F, 11, "bold"), bd=0, relief="flat",
                    fg="#10131a", bg=CAT_COLOR[FOCUS], activebackground="#8ee6ad",
                    cursor="hand2", pady=px(4))
    btn.pack(side="left", fill="x", expand=True)
    pbtn = Btn(brow, text="PAUSE", font=(F, 11, "bold"), bd=0, relief="flat",
                     fg="#10131a", bg=CAT_COLOR[NEUTRAL], activebackground="#f7d98a",
                     cursor="hand2", pady=px(4), width=8)

    # app list
    lbl_list = tk.Label(body, bg=BG, fg=DIM, font=(F, 8), anchor="w")
    lbl_list.pack(fill="x", padx=px(14))
    rows = []
    for _ in range(5):
        fr = tk.Frame(body, bg=BG, cursor="hand2")
        fr.pack(fill="x", padx=px(14))
        dot = tk.Label(fr, bg=BG, fg=DIM, font=(F, 9), text="●", pady=0)
        dot.pack(side="left")
        nm = tk.Label(fr, bg=BG, fg=INK, font=(F, 9), anchor="w", pady=0)
        nm.pack(side="left", padx=(4, 0))
        tm = tk.Label(fr, bg=BG, fg=DIM, font=(F, 9), pady=0)
        tm.pack(side="right")
        row = {"frame": fr, "dot": dot, "name": nm, "time": tm, "app": None}
        for wdg in (fr, dot, nm, tm):
            wdg.bind("<Button-1>", lambda e, r=row: on_row(r))
        rows.append(row)

    foot = tk.Frame(body, bg=BG)
    foot.pack(fill="x", padx=px(14), pady=(px(6), px(10)))

    def small(text, cmd):
        b = Btn(foot, text=text, command=cmd, font=(F, 9), bd=0, relief="flat",
                      bg=PANEL, fg=INK, activebackground="#33334a",
                      activeforeground=INK, cursor="hand2", padx=px(4), pady=px(2))
        b.pack(side="left", expand=True, fill="x", padx=2)
        return b

    # -- actions ------------------------------------------------------------
    def speak(text):
        state["bubble"] = text
        state["flash_until"] = time.monotonic() + 1.0
        state["said_at"] = time.monotonic()
        state["mbub_frame"] = 0
        state["mbub_on"] = True
        show_bubble()

    CONFETTI = ["#ff6b6b", "#ffd93d", "#6bcb77", "#4d96ff", "#c77dff", "#ff9f43", "#ffffff"]

    def party(frames, big=False):
        """Confetti burst, rainbow body, star eyes."""
        state["party_until"] = max(state["party_until"], time.monotonic() + frames * 0.08)
        for _ in range(40 if big else 18):
            ang = random.uniform(0, 2 * math.pi)
            spd = random.uniform(2, 6 if big else 4) * 12.5
            emit("conf", 52.0, 50.0, vx=math.cos(ang) * spd, vy=math.sin(ang) * spd - 38, g=55,
                 life=random.uniform(1.1, 2.1), c=random.choice(CONFETTI))

    def show_bubble():
        """Full view: the text panel. Mini view: a chat bubble that pops out to Sprocket's left."""
        if not state["mini"]:
            bubble.config(text="%s: %s" % (MASCOT, state["bubble"]))
        else:
            draw_mbub()

    POP = [0.35, 0.7, 1.1, 1.0]

    def draw_mbub():
        mbub.delete("all")
        if not state["mini"] or not state["mbub_on"]:
            return
        f = state["mbub_frame"]
        s = POP[f] if f < len(POP) else 1.0
        pad, tail = px(9), px(13)
        tid = mbub.create_text(0, 0, text=state["bubble"], width=MBUB_W - tail - 2 * pad - px(8),
                               font=(F, 9), fill="#10131a", anchor="nw", justify="left")
        x0, y0, x1, y1 = mbub.bbox(tid)
        tw, th = x1 - x0, y1 - y0
        right = MBUB_W - tail
        left = right - tw - 2 * pad
        top, bot = px(4), px(4) + th + 2 * pad
        need = bot + px(4)
        if int(mbub.cget("height")) != need:
            mbub.config(height=max(px(40), need))
        r = px(10)
        pts = [left + r, top, right - r, top, right, top, right, top + r,
               right, bot - r, right, bot, right - r, bot, left + r, bot,
               left, bot, left, bot - r, left, top + r, left, top]
        mbub.create_polygon(pts, smooth=True, fill="#fff7e0", outline="#10131a", width=2)
        ty = min(top + px(16), bot - px(8))                                   # tail toward Sprocket
        mbub.create_polygon(right - 2, ty - px(6), MBUB_W - px(1), ty - px(2), right - 2, ty + px(5),
                            fill="#fff7e0", outline="#10131a", width=2)
        mbub.create_line(right - 2, ty - px(5), right - 2, ty + px(4), fill="#fff7e0", width=3)
        mbub.tag_raise(tid)
        mbub.move(tid, left + pad, top + pad)
        if s != 1.0:
            mbub.delete(tid)
            mbub.scale("all", MBUB_W, ty, s, s)

    def handle(events):
        for kind, text in events:
            if kind == "save":
                save_data(data)
            else:
                speak(text)
                react(kind)
                if kind in PARTY:
                    party(PARTY[kind], big=kind in ("mega", "level_up", "goal", "week_goal"))

    def toggle():
        now = datetime.now()
        state["paused"] = False
        if eng.s:
            eng.clock_out(now)
            state["mood"] = "sleep"
        else:
            eng.clock_in(now)
            state["last_tick"] = None
            state["mood"] = "neutral"
        handle(eng.tick(0, None, 0, now))
        save_data(data)
        refresh()

    def toggle_pause():
        if not eng.s:
            return
        state["paused"] = not state["paused"]
        state["last_tick"] = None
        state["mood"] = "sleep" if state["paused"] else "neutral"
        eng.say("pause" if state["paused"] else "resume")
        handle(eng.tick(0, None, 0, datetime.now()))
        save_data(data)
        refresh()

    def on_row(row):
        if row["app"]:
            cat = eng.cycle_category(row["app"])
            save_data(data)
            speak("Noted. %s now counts as %s." % (row["app"], cat))
            refresh()

    def on_goal(_e=None):
        if state.get("settings_win") is not None:
            try:
                state["settings_win"].lift()
                return
            except tk.TclError:
                state["settings_win"] = None
        top = tk.Toplevel(root, bg=BG)
        state["settings_win"] = top
        top.title("%s settings" % APP_TITLE)
        top.attributes("-topmost", True)
        top.resizable(False, False)

        def close():
            state["settings_win"] = None
            top.destroy()
        top.protocol("WM_DELETE_WINDOW", close)

        def entry(parent, value):
            e = tk.Entry(parent, width=6, justify="center", font=(F, 10), bg=PANEL, fg=INK,
                         insertbackground=INK, relief="flat", disabledbackground=BG,
                         disabledforeground=DIM)
            e.insert(0, "%g" % value)
            return e

        tk.Label(top, bg=BG, fg=INK, font=(F, 12, "bold"),
                 text="Hours").pack(padx=16, pady=(12, 6), anchor="w")

        r1 = tk.Frame(top, bg=BG)
        r1.pack(fill="x", padx=16, pady=2)
        tk.Label(r1, bg=BG, fg=INK, font=(F, 9, "bold"), text="Weekly goal",
                 width=12, anchor="w").pack(side="left")
        e_week = entry(r1, data.get("week_goal_hours", DEFAULT_WEEK_GOAL_HOURS))
        e_week.pack(side="left")
        tk.Label(r1, bg=BG, fg=DIM, font=(F, 9), text="hours, Monday to Sunday").pack(side="left", padx=6)

        cur_day = data.get("day_goal_hours") or 0
        mode = tk.StringVar(top, "fixed" if cur_day > 0 else "auto")
        tk.Label(top, bg=BG, fg=INK, font=(F, 9, "bold"), text="Daily goal",
                 anchor="w").pack(fill="x", padx=16, pady=(8, 0))

        def radio(parent, text, value):
            return tk.Radiobutton(parent, text=text, variable=mode, value=value, command=lambda: sync(),
                                  bg=BG, fg=INK, selectcolor=PANEL, activebackground=BG,
                                  activeforeground=INK, font=(F, 9), anchor="w", bd=0,
                                  highlightthickness=0)
        radio(top, "Auto: spread what is left of the week over the days left", "auto").pack(
            fill="x", padx=14)
        r2 = tk.Frame(top, bg=BG)
        r2.pack(fill="x", padx=14)
        radio(r2, "Fixed:", "fixed").pack(side="left")
        e_day = entry(r2, cur_day if cur_day > 0 else round(
            data.get("week_goal_hours", DEFAULT_WEEK_GOAL_HOURS) / 5.0, 1))
        e_day.pack(side="left")
        tk.Label(r2, bg=BG, fg=DIM, font=(F, 9), text="hours every day").pack(side="left", padx=6)

        lbl_err = tk.Label(top, bg=BG, fg=CAT_COLOR[DISTRACT], font=(F, 9), anchor="w")
        lbl_err.pack(fill="x", padx=16, pady=(6, 0))

        def sync():
            e_day.config(state="normal" if mode.get() == "fixed" else "disabled")

        def num(e, lo, hi, name):
            try:
                v = float(e.get().strip().replace(",", "."))
            except ValueError:
                v = None
            if v is None or not (lo <= v <= hi):
                lbl_err.config(text="%s: a number from %g to %g" % (name, lo, hi))
                return None
            return round(v, 2)

        def apply(_e=None):
            wk = num(e_week, 1, 168, "Weekly goal")
            if wk is None:
                return
            dy = 0
            if mode.get() == "fixed":
                dy = num(e_day, 0.25, 24, "Daily goal")
                if dy is None:
                    return
            data["week_goal_hours"] = wk
            data["day_goal_hours"] = dy
            save_data(data)
            close()
            speak("New targets: %gh a week, %s a day. I have updated my tiny clipboard."
                  % (wk, fmt_short(eng.day_target(date.today())) if not dy else "%gh" % dy))
            refresh()

        rb = tk.Frame(top, bg=BG)
        rb.pack(fill="x", padx=16, pady=(8, 12))
        Btn(rb, text="Save", command=apply, font=(F, 9, "bold"), bd=0, relief="flat",
                  fg="#10131a", bg=CAT_COLOR[FOCUS], activebackground="#8ee6ad",
                  cursor="hand2", padx=px(10), pady=px(2)).pack(side="right")
        Btn(rb, text="Cancel", command=close, font=(F, 9), bd=0, relief="flat",
                  bg=PANEL, fg=INK, activebackground="#33334a", activeforeground=INK,
                  cursor="hand2", padx=px(8), pady=px(2)).pack(side="right", padx=6)
        top.bind("<Return>", apply)
        top.bind("<Escape>", lambda _e: close())
        sync()
        top.update_idletasks()
        x = root.winfo_x() + 20
        y = root.winfo_y() + 40
        x = max(0, min(x, root.winfo_screenwidth() - top.winfo_reqwidth()))
        y = max(0, min(y, root.winfo_screenheight() - top.winfo_reqheight() - 40))
        top.geometry("+%d+%d" % (x, y))
        e_week.focus_set()
        e_week.selection_range(0, "end")

    def on_export():
        try:
            p1, _p2 = eng.export_csv(EXPORT_DIR, datetime.now())
        except OSError as e:
            messagebox.showerror(APP_TITLE, "Export failed:\n%s" % e, parent=root)
            return
        speak("Exported two CSV files. Sessions and per-app minutes. Very official.")
        try:
            if IS_WIN:
                os.startfile(os.path.dirname(p1))
            else:
                subprocess.Popen(["open" if IS_MAC else "xdg-open", os.path.dirname(p1)])
        except OSError:
            pass

    def on_copy():
        root.clipboard_clear()
        root.clipboard_append(eng.summary_text(date.today()))
        speak("Today's summary is on your clipboard. Paste it somewhere impressive.")

    def on_badges():
        top = tk.Toplevel(root, bg=BG)
        top.title("Badges")
        top.attributes("-topmost", True)
        top.resizable(False, False)
        have = len(data["badges"])
        tk.Label(top, bg=BG, fg=INK, font=(F, 12, "bold"),
                 text="Badges  %d / %d" % (have, len(BADGES))).pack(padx=16, pady=(12, 6), anchor="w")
        for bid, name, desc in BADGES:
            got = bid in data["badges"]
            fr = tk.Frame(top, bg=BG)
            fr.pack(fill="x", padx=16, pady=1)
            tk.Label(fr, bg=BG, fg="#ffd166" if got else "#44445a", font=(F, 11),
                     text="★" if got else "☆").pack(side="left")
            tk.Label(fr, bg=BG, fg=INK if got else DIM, font=(F, 9, "bold"),
                     text=name, width=18, anchor="w").pack(side="left", padx=(6, 0))
            tk.Label(fr, bg=BG, fg=DIM, font=(F, 9), text=desc, anchor="w").pack(side="left")
        tk.Label(top, bg=BG).pack(pady=4)

    btn.config(command=toggle)
    pbtn.config(command=toggle_pause)
    mini_btn.config(command=lambda: toggle_pause() if eng.s else toggle())
    lbl_goal.bind("<Button-1>", on_goal)
    small("Export CSV", on_export)
    small("Copy today", on_copy)
    small("Badges", on_badges)
    small("Settings", on_goal)

    # -- mini view: just Sprocket and the bubble, see-through, parked on the top edge
    def place(default_xy):
        root.update_idletasks()
        w, h = root.winfo_reqwidth(), root.winfo_reqheight()
        x, y = default_xy(w, h)
        x = max(0, min(x, root.winfo_screenwidth() - w))
        y = max(0, min(y, root.winfo_screenheight() - h))
        root.geometry("+%d+%d" % (x, y))

    def set_mini(on):
        state["mini"] = data["mini"] = bool(on)
        root.withdraw()
        if on:
            head.pack_forget()
            body.pack_forget()
            for w in (root, mrow, cv):
                w.config(bg=KEY)
            mrow.pack_propagate(True)
            mrow.pack_configure(padx=0, pady=0)
            cv.config(width=px(104 * MINI_SCALE), height=px(104 * MINI_SCALE))
            bubble.pack_forget()
            mbub.config(bg=KEY)
            mbub.pack(side="left", before=cv, anchor="n")
            mini_box.pack(side="left", after=cv, anchor="n", pady=px(6), padx=(px(2), 0))
            root.overrideredirect(True)
            try:
                if IS_WIN:
                    root.attributes("-transparentcolor", KEY)
                elif IS_MAC:
                    root.attributes("-transparent", True)
            except tk.TclError:
                pass
            show_bubble()
            pos = data.get("mini_pos")
            place(lambda w, h: tuple(pos) if pos else ((root.winfo_screenwidth() - px(380)) // 2, 0))
        else:
            root.overrideredirect(False)
            try:
                if IS_WIN:
                    root.attributes("-transparentcolor", "")
                elif IS_MAC:
                    root.attributes("-transparent", False)
            except tk.TclError:
                pass
            for w in (root, mrow, cv):
                w.config(bg=BG)
            mini_box.pack_forget()
            head.pack(fill="x", padx=px(14), pady=(px(8), 0), before=mrow)
            mrow.pack_configure(padx=px(10), pady=(px(2), 0))
            mrow.config(height=px(108))
            mrow.pack_propagate(False)
            cv.config(width=px(104), height=px(104))
            mbub.pack_forget()
            bubble.config(wraplength=px(138), pady=px(6))
            bubble.pack(side="left", after=cv, fill="both", expand=True, padx=px(4), pady=px(8))
            body.pack(fill="x", after=mrow)
            show_bubble()
            refresh()
            place(lambda w, h: (root.winfo_screenwidth() - w - px(24),
                                root.winfo_screenheight() - h - px(90)))
        root.deiconify()
        root.attributes("-topmost", True)
        save_data(data)

    def drag_start(e):
        if state["mini"]:
            state["drag"] = (e.x_root - root.winfo_x(), e.y_root - root.winfo_y())

    def drag_move(e):
        if state["mini"] and state["drag"]:
            root.geometry("+%d+%d" % (e.x_root - state["drag"][0], max(0, e.y_root - state["drag"][1])))

    def drag_end(_e):
        if state["mini"] and state["drag"]:
            state["drag"] = None
            data["mini_pos"] = [root.winfo_x(), root.winfo_y()]
            save_data(data)

    def switch_persona(name):
        data["persona"] = set_persona(name)
        save_data(data)
        speak("%s. %s" % (PERSONAS[name][0], PERSONAS[name][1]))
        refresh()

    def popup(e):
        m = tk.Menu(root, tearoff=0)
        m.add_command(label="Clock out" if eng.s else "Clock in", command=toggle)
        if eng.s:
            m.add_command(label="Resume" if state["paused"] else "Pause", command=toggle_pause)
        m.add_command(label="Full view" if state["mini"] else "Mini view",
                      command=lambda: set_mini(not state["mini"]))
        m.add_command(label="Copy today", command=on_copy)
        m.add_command(label="Settings (hours)", command=on_goal)
        for name in PERSONAS:
            if name != PERSONA:
                m.add_command(label="Switch to %s" % PERSONAS[name][0],
                              command=lambda name=name: switch_persona(name))
        m.add_separator()
        m.add_command(label="Quit", command=on_close)
        m.tk_popup(e.x_root, e.y_root)

    for wdg in (cv, bubble, mbub, mini_box, mini_timer):
        wdg.bind("<ButtonPress-1>", drag_start)
        wdg.bind("<B1-Motion>", drag_move)
        wdg.bind("<ButtonRelease-1>", drag_end)
        wdg.bind("<Double-Button-1>", lambda e: set_mini(not state["mini"]))
        wdg.bind("<Button-3>", popup)
        if IS_MAC:                        # right-click is button 2 on older macOS Tk; ctrl-click too
            wdg.bind("<Button-2>", popup)
            wdg.bind("<Control-Button-1>", popup)
    small("Mini", lambda: set_mini(True))

    # -- drawing ------------------------------------------------------------
    MOOD_COLOR = {"sleep": "#5b6b8c", FOCUS: CAT_COLOR[FOCUS], NEUTRAL: CAT_COLOR[NEUTRAL],
                  DISTRACT: CAT_COLOR[DISTRACT], "neutral": CAT_COLOR[NEUTRAL], "idle": "#5b6b8c"}

    meter = AudioMeter()
    INKC = "#10131a"
    FRAME_MS = 33                       # ~30 frames a second
    MSG_APPS = {"Telegram", "WhatsApp", "WeChat", "LINE", "Slack", "Whatsapp.root", "Signal", "Messenger"}
    CODE_APPS = {"VS Code", "Cursor", "Terminal", "GitHub", "Stack Overflow"}
    NERD_APPS = {"Excel", "Google Sheets", "Google Docs", "Word", "Linear", "Notion", "Acrobat",
                 "Calendar", "PowerPoint", "Google Slides", "Obsidian", "Notepad", "Figma", "Canva"}
    MAIL_APPS = {"Gmail", "Outlook"}
    # event kind -> (face, seconds) : a short reaction that overrides the scene face
    REACT = {"jackpot": ("money", 3.5), "mega": ("money", 6.0), "combo": ("smug", 2.5),
             "badge": ("heart", 3.5), "married": ("heart", 3.5), "distract_3": ("sus", 4.0),
             "distract_10": ("angry", 4.0), "distract_20": ("cry", 5.0), "switching": ("dizzy", 4.5),
             "idle_back": ("wave", 3.0), "ai_back": ("wave", 3.0), "focus_25": ("laser", 3.0),
             "focus_50": ("laser", 4.0), "focus_90": ("laser", 5.0), "night": ("yawn", 3.0),
             "meeting_start": ("serious", 3.0), "meeting_end": ("phew", 4.0),
             "clock_in_morning": ("wave", 2.5), "clock_in_day": ("wave", 2.5),
             "clock_in_night": ("wave", 2.5), "clock_out_good": ("wave", 3.0),
             "clock_out_meh": ("wave", 3.0), "clock_out_short": ("shock", 3.0),
             "resume": ("wave", 2.0), "ai_smoke": ("smug", 2.0)}

    def listen():
        """Poll the speaker level ~25x a second and mark beats: a jump well above the recent average."""
        lv = meter.peak()
        if lv is not None:
            state["lvl_fast"] = 0.5 * state["lvl_fast"] + 0.5 * lv
            state["lvl_avg"] = 0.96 * state["lvl_avg"] + 0.04 * lv
            now_ = time.monotonic()
            # music counts as "on" after ~2 s of steady sound, fades after ~3 s of quiet.
            # Never during a meeting: voices are not a beat.
            if state["lvl_avg"] > 0.04 and not state["meeting"]:
                state["music"] = min(1.0, state["music"] + 0.02)
            else:
                state["music"] = max(0.0, state["music"] - (0.1 if state["meeting"] else 0.013))
            if (state["music"] > 0.5 and state["lvl_fast"] > state["lvl_avg"] * 1.3
                    and state["lvl_fast"] > 0.06 and now_ - state["last_beat"] > 0.28):
                state["last_beat"] = now_
                state["beat_n"] += 1
                state["hue_kick"] = (state["hue_kick"] + random.uniform(0.12, 0.38)) % 1.0
                if state["beat_n"] % 4 == 0:
                    emit("text", random.choice([18, 86]), 34, vy=-20, life=1.9,
                         c=random.choice(CONFETTI), txt=random.choice("\u266a\u266b"), size=12)
        root.after(40, listen)

    def shift_hue(hexcol, dh, sat=0.0):
        r, g, b = (int(hexcol[i:i + 2], 16) / 255.0 for i in (1, 3, 5))
        h, l, s = colorsys.rgb_to_hls(r, g, b)
        r, g, b = colorsys.hls_to_rgb((h + dh) % 1.0, l, min(1.0, s + sat))
        return "#%02x%02x%02x" % (int(r * 255), int(g * 255), int(b * 255))

    def mix(c1, c2, a):
        p = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
        q = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
        return "#%02x%02x%02x" % tuple(int(p[i] + (q[i] - p[i]) * a) for i in range(3))

    def emit(kind, x, y, vx=0.0, vy=0.0, life=1.0, c="#ffffff", txt="", g=0.0, size=4):
        if len(state["fx"]) < 140:
            state["fx"].append({"k": kind, "x": x, "y": y, "vx": vx, "vy": vy, "g": g,
                                "t0": time.monotonic(), "life": life, "c": c, "txt": txt, "s": size})

    def update_scene():
        """Work out what Sprocket is doing from what the user is doing."""
        if not eng.s:
            sc = "sleep"
        elif state["paused"]:
            sc = "break"
        elif state["meeting"]:
            sc = "meeting"
        elif state["mood"] == "idle":
            sc = "aibreak" if eng.idle_ai else ("stare" if eng.idle_run < 300 else "doze")
        else:
            app = eng.last_app
            cat = eng.category(app) if app else NEUTRAL
            if cat == DISTRACT:
                sc = "sus" if eng.distract_run < 180 else ("angry" if eng.distract_run < 600 else "cry")
            elif app in AI_APPS:
                sc = "ai"
            elif app in MSG_APPS:
                sc = "msg"
            elif app in CODE_APPS:
                sc = "code"
            elif app in MAIL_APPS:
                sc = "mail"
            elif app in NERD_APPS:
                sc = "nerd"
            elif app == "LinkedIn":
                sc = "biz"
            else:
                sc = "focus" if cat == FOCUS else "neutral"
        if sc != state["scene"]:
            state["scene"] = sc
            state["scene_t0"] = time.monotonic()
        state["locked"] = bool(eng.s) and not state["paused"] and eng.focus_streak >= 25 * 60 \
            and sc in ("ai", "msg", "code", "mail", "nerd", "biz", "focus")
        h = datetime.now().hour
        state["night"] = h >= 23 or h < 5

    def react(kind):
        if kind in REACT:
            state["react"], secs = REACT[kind]
            state["react_until"] = time.monotonic() + secs

    # scene -> (eyes, mouth, base colour override or None)
    SCENES = {
        "sleep": ("closed", "sleep", "#5b6b8c"), "doze": ("closed", "sleep", "#5b6b8c"),
        "stare": ("stare", "flat", "#7a86a3"), "break": ("half", "cig", "#8d8aa8"),
        "aibreak": ("half", "cig", "#8d8aa8"), "meeting": ("serious", "talk", "#4d96ff"),
        "msg": ("down", "tongue", None), "ai": ("up", "smirk", None), "code": ("shades", "flat", None),
        "nerd": ("nerd", "teeth", None), "mail": ("focus", "wavy", None), "biz": ("half", "smirk", None),
        "sus": ("side", "flat", "#f2c14e"), "angry": ("angry", "grit", "#ff5a5a"),
        "cry": ("cry", "frown", "#6c8cff"), "focus": ("normal", "smile", None),
        "neutral": ("normal", "flat", None)}
    FACES = {"money": ("money", "grin"), "smug": ("half", "smirk"), "heart": ("heart", "smile"),
             "sus": ("side", "flat"), "angry": ("angry", "grit"), "cry": ("cry", "frown"),
             "dizzy": ("dizzy", "wavy"), "wave": ("happy", "grin"), "laser": ("laser", "flat"),
             "yawn": ("closed", "yawn"), "serious": ("serious", "flat"), "phew": ("happy", "o"),
             "shock": ("wide", "o")}
    TRICKS = ["spin", "sneeze", "wiggle", "jump", "moonwalk", "stretch", "peek", "look", "yawn",
              "flex", "blep"]

    def fs(n):
        return max(6, int(n * (MINI_SCALE if state["mini"] else 1.0)))

    def d_eyes(y, style, ph, col, t):
        I = INKC

        def whites(g=0.0):
            cv.create_oval(28 - g, y + 32 - g, 56 + g, y + 60 + g, fill="#ffffff", width=0)
            cv.create_oval(61 - g * .6, y + 40 - g * .6, 77 + g * .6, y + 56 + g * .6, fill="#ffffff", width=0)

        def pupils(dx=0.0, dy=0.0, r1=6.0, r2=3.5, c=I):
            cv.create_oval(43 + dx - r1, y + 47 + dy - r1, 43 + dx + r1, y + 47 + dy + r1, fill=c, width=0)
            cv.create_oval(69.5 + dx * .6 - r2, y + 48.5 + dy * .6 - r2,
                           69.5 + dx * .6 + r2, y + 48.5 + dy * .6 + r2, fill=c, width=0)
            if r1 > 4:                                        # catchlight
                cv.create_oval(44 + dx, y + 43 + dy, 47 + dx, y + 46 + dy, fill="#ffffff", width=0)

        def lids(frac):
            cv.create_rectangle(26, y + 30, 58, y + 32 + 28 * frac, fill=col, width=0)
            cv.create_rectangle(59, y + 38, 79, y + 40 + 16 * frac, fill=col, width=0)
            cv.create_line(29, y + 32 + 28 * frac, 55, y + 32 + 28 * frac, fill=I, width=2)
            cv.create_line(62, y + 40 + 16 * frac, 76, y + 40 + 16 * frac, fill=I, width=2)

        drift = math.sin(ph * 0.4) * 3
        if style == "closed":
            cv.create_line(30, y + 46, 54, y + 46, fill=I, width=3)
            cv.create_line(62, y + 48, 76, y + 48, fill=I, width=3)
        elif style == "happy":
            cv.create_arc(30, y + 40, 54, y + 60, start=20, extent=140, style="arc", outline=I, width=3)
            cv.create_arc(62, y + 44, 76, y + 56, start=20, extent=140, style="arc", outline=I, width=3)
        elif style == "star":
            for cx, cy, R in ((42, y + 46, 11), (69, y + 48, 7)):
                pts = []
                for i in range(10):
                    r = R if i % 2 == 0 else R * 0.42
                    a = -math.pi / 2 + i * math.pi / 5 + ph * 0.6
                    pts += [cx + r * math.cos(a), cy + r * math.sin(a)]
                cv.create_polygon(pts, fill="#ffd93d", outline=I)
        elif style == "money":
            whites(1)
            cv.create_text(42, y + 46, text="$", fill="#1f9d55", font=(F, fs(17), "bold"))
            cv.create_text(69, y + 48, text="$", fill="#1f9d55", font=(F, fs(10), "bold"))
        elif style == "heart":
            b = 1 + 0.15 * math.sin(ph * 4)
            for cx, cy, R in ((42, y + 47, 0.85 * b), (69, y + 49, 0.5 * b)):
                pts = []
                for i in range(24):
                    a = i * math.pi / 12
                    pts += [cx + R * 16 * math.sin(a) ** 3,
                            cy - R * (13 * math.cos(a) - 5 * math.cos(2 * a) - 2 * math.cos(3 * a) - math.cos(4 * a))]
                cv.create_polygon(pts, fill="#ff3b6b", outline=I)
        elif style == "dizzy":
            whites()
            for cx, cy, R in ((42, y + 46, 10), (69, y + 48, 6)):
                pts = []
                for i in range(14):
                    a = ph * 3 + i * 0.75
                    r = R * i / 14.0
                    pts += [cx + r * math.cos(a), cy + r * math.sin(a)]
                cv.create_line(pts, fill=I, width=2, smooth=True)
        elif style == "wide":
            whites(3)
            pupils(r1=2.5, r2=1.8)
        elif style == "side":
            whites()
            pupils(dx=7 * (1 if math.sin(ph * 0.25) > -0.6 else -1), r1=5, r2=3)
            lids(0.3)
        elif style == "half":
            whites()
            pupils(dx=drift * 0.5, dy=3)
            lids(0.45)
        elif style == "serious":
            whites()
            pupils(dx=drift * 0.3)
            cv.create_line(29, y + 31, 55, y + 33, fill=I, width=3)
            cv.create_line(62, y + 39, 77, y + 39, fill=I, width=3)
        elif style == "angry":
            whites()
            pupils(r1=4.5, r2=3)
            cv.create_line(27, y + 28, 56, y + 40, fill=I, width=4)
            cv.create_line(60, y + 44, 80, y + 36, fill=I, width=4)
        elif style == "cry":
            cv.create_arc(30, y + 42, 54, y + 62, start=200, extent=140, style="arc", outline=I, width=3)
            cv.create_arc(62, y + 46, 76, y + 58, start=200, extent=140, style="arc", outline=I, width=3)
            off = (ph * 9) % 8
            for x0 in (36, 48, 69):
                cv.create_line(x0, y + 56, x0, y + 84, fill="#bfe3ff", width=3, dash=(5, 3), dashoffset=int(-off))
        elif style == "laser":
            whites()
            pupils(c="#ff2d2d", r1=5, r2=3)
            fl = 2 + 2 * math.sin(ph * 9)
            cv.create_line(43, y + 47, 43 - 40, y + 47 + 26 + fl, fill="#ff2d2d", width=3)
            cv.create_line(69.5, y + 48.5, 69.5 + 34, y + 48.5 + 28 - fl, fill="#ff2d2d", width=2)
        elif style == "up":
            whites()
            pupils(dx=4 * math.sin(ph * 0.5), dy=-4)
        elif style == "down":
            whites()
            pupils(dx=-3 + 1.5 * math.sin(ph * 2.2), dy=5, r1=5, r2=3)
        elif style == "focus":
            whites()
            pupils(dx=5 * math.sin(ph * 1.6), dy=2, r1=5, r2=3)
        elif style == "stare":
            whites(1)
            pupils(r1=3, r2=2)
            cv.create_arc(30, y + 56, 54, y + 66, start=200, extent=140, style="arc", outline="#4a5573", width=2)
        elif style == "shades":
            age = t - state["scene_t0"]
            ys = y - 46 * max(0.0, 1 - age / 0.7)             # deal-with-it drop
            cv.create_polygon(24, ys + 38, 58, ys + 38, 58, ys + 46, 52, ys + 54, 30, ys + 54, 24, ys + 46,
                              fill=I, outline=I)
            cv.create_polygon(60, ys + 40, 82, ys + 40, 82, ys + 46, 78, ys + 52, 64, ys + 52, 60, ys + 46,
                              fill=I, outline=I)
            cv.create_line(20, ys + 40, 84, ys + 41, fill=I, width=3)
            cv.create_line(30, ys + 42, 36, ys + 42, fill="#ffffff", width=2)
            cv.create_line(34, ys + 46, 40, ys + 46, fill="#ffffff", width=2)
        elif style == "nerd":
            whites()
            pupils(dx=4 * math.sin(ph * 1.4), dy=1, r1=4.5, r2=3)
            cv.create_oval(25, y + 29, 59, y + 63, outline=I, width=3)
            cv.create_oval(59, y + 37, 80, y + 58, outline=I, width=3)
            cv.create_line(18, y + 44, 25, y + 45, fill=I, width=3)
        else:
            whites()
            pupils(dx=drift)

    def d_mouth(y, style, ph, t):
        I = INKC
        if style == "smile":
            cv.create_arc(38, y + 54, 68, y + 76, start=200, extent=140, style="arc", outline=I, width=3)
        elif style == "o":
            cv.create_oval(46, y + 64, 60, y + 78, fill=I, width=0)
        elif style == "sleep":
            r = 3 + 1.5 * math.sin(ph * 0.5)
            cv.create_oval(52 - r, y + 68 - r, 52 + r, y + 68 + r, fill=I, width=0)
        elif style == "grin":
            cv.create_oval(40, y + 62, 66, y + 80, fill=I, width=0)
            cv.create_oval(46, y + 72, 60, y + 80, fill="#ff6b6b", width=0)
        elif style == "smirk":
            cv.create_line(42, y + 71, 56, y + 72, 67, y + 64, fill=I, width=3, smooth=True)
        elif style == "frown":
            cv.create_arc(40, y + 66, 66, y + 86, start=20, extent=140, style="arc", outline=I, width=3)
        elif style == "tongue":
            cv.create_arc(38, y + 54, 68, y + 76, start=200, extent=140, style="arc", outline=I, width=3)
            cv.create_oval(57, y + 70, 66, y + 82, fill="#ff6b8b", outline=I)
        elif style == "wavy":
            pts = []
            for i in range(7):
                pts += [40 + i * 4.3, y + 70 + (3 if i % 2 else -3) * math.cos(ph * 2)]
            cv.create_line(pts, fill=I, width=3)
        elif style == "yawn":
            cv.create_oval(42, y + 58, 64, y + 84, fill=I, width=0)
            cv.create_oval(47, y + 74, 59, y + 84, fill="#ff6b6b", width=0)
        elif style == "grit":
            cv.create_rectangle(40, y + 64, 66, y + 76, fill="#ffffff", outline=I, width=2)
            for x0 in (46.5, 53, 59.5):
                cv.create_line(x0, y + 64, x0, y + 76, fill=I, width=1)
        elif style == "teeth":
            cv.create_arc(38, y + 54, 68, y + 76, start=200, extent=140, style="arc", outline=I, width=3)
            cv.create_rectangle(49, y + 74, 57, y + 81, fill="#ffffff", outline=I)
        elif style == "talk":
            h = 2 + 5 * abs(math.sin(ph * 2.3)) * (1 if math.sin(ph * 0.31) > -0.2 else 0)
            cv.create_oval(45, y + 69 - h, 61, y + 69 + h, fill=I, width=0)
        elif style == "cig":
            cv.create_line(42, y + 70, 60, y + 69, fill=I, width=3)
        else:
            cv.create_line(42, y + 70, 64, y + 68, fill=I, width=3)

    def draw_mascot():
        t = time.monotonic()
        dt = min(0.12, t - state["last_frame"]) if state["last_frame"] else 0.033
        state["last_frame"] = t
        if state["mini"]:
            if state["mbub_on"] and t - state["said_at"] > 14:
                state["mbub_on"] = False
                draw_mbub()
            elif state["mbub_on"] and state["mbub_frame"] < len(POP):
                idx = min(len(POP), int((t - state["said_at"]) / 0.07))
                if idx != state["mbub_frame"]:
                    state["mbub_frame"] = idx
                    draw_mbub()
        state["phase"] += dt * 2.75
        ph, mood, sc = state["phase"], state["mood"], state["scene"]
        age = t - state["scene_t0"]
        eyes, mouth, base = SCENES.get(sc, SCENES["neutral"])
        asleep = sc in ("sleep", "doze")
        calm = asleep or sc in ("break", "aibreak", "stare", "meeting")
        partying = t < state["party_until"]
        rx = state["react"] if t < state["react_until"] else ""
        if rx:
            eyes, mouth = FACES[rx]
        dancing = state["music"] > 0.5 and not asleep and sc != "meeting"

        # ---- random antics ----------------------------------------------------
        if not calm and not partying and not rx and not state["trick_kind"] \
                and random.random() < dt / 16.0:
            state["trick_kind"] = "yawn" if (state["night"] and random.random() < 0.5) \
                else random.choice(TRICKS)
            state["trick_t0"] = t
            state["hue_kick"] += random.choice([-0.3, 0.3, 0.5])
        trick, tp = state["trick_kind"], 0.0
        if trick:
            tp = (t - state["trick_t0"]) / 1.9
            if tp >= 1 or calm:
                trick = state["trick_kind"] = ""

        # ---- body motion -------------------------------------------------------
        speed = 0.5 if calm else (1.8 if sc in ("sus", "angry") else 1.0)
        bob = math.sin(ph * speed) * (2 if calm else 4)
        hop, sway, sq = 0.0, 0.0, math.sin(ph * speed) * 2
        if t < state["flash_until"]:
            hop = -abs(math.sin(ph * 1.5)) * 6
        if partying:
            hop = -abs(math.sin(ph * 3)) * 14
        if sc == "meeting":                                   # nodding along
            bob = max(0.0, math.sin(ph * 0.9)) * 3 if math.sin(ph * 0.17) > 0 else 0
        elif sc in ("msg", "code", "mail", "nerd") and not partying:
            bob = math.sin(ph * 5) * 1.2                      # busy little jitter
        elif sc == "angry":
            sway = math.sin(ph * 14) * 2
        elif sc == "cry":
            bob = abs(math.sin(ph * 3)) * 3
        elif sc == "sus":
            sway = -3
        if state["locked"] and not partying:
            sway += math.sin(ph * 17) * 0.8
        if dancing:
            bt = t - state["last_beat"]
            if bt < 0.36:
                hop = min(hop, -16 * math.sin(bt / 0.36 * math.pi))
                if bt < 0.12:
                    sq = -4
            sway += 6 if state["beat_n"] % 2 else -6
            bob = 0
        if trick == "jump":
            hop = -math.sin(tp * math.pi) * 22
        elif trick == "wiggle":
            sq = math.sin(ph * 6) * 7
        elif trick == "spin":
            sq = math.cos(tp * 2 * math.pi) * 18 - 18
        elif trick == "moonwalk":
            sway += math.sin(tp * 2 * math.pi) * 14
        elif trick == "stretch":
            sq = -9 * math.sin(tp * math.pi)
            hop = -8 * math.sin(tp * math.pi)
        elif trick == "peek":
            hop = 46 * max(0.0, math.sin(min(1.0, tp * 1.4) * math.pi)) ** 0.6
        elif trick == "look":
            eyes = "side"
        elif trick == "yawn":
            eyes, mouth = "closed", "yawn"
        elif trick == "flex":
            eyes, mouth = "half", "smirk"
        elif trick == "blep":
            eyes, mouth = "happy", "tongue"
        y = 10 + bob + hop

        # ---- colour ---------------------------------------------------------
        col = base or MOOD_COLOR.get(mood, CAT_COLOR[NEUTRAL])
        if not dancing:
            state["hue_kick"] *= math.exp(-0.19 * dt)
        if base is None or dancing:
            col = shift_hue(col, math.sin(ph * 0.035) * 0.13 + state["hue_kick"], sat=0.12)
        if partying:
            col = CONFETTI[int(ph * 2) % 6]
        if state["locked"] and not partying:
            col = mix(col, "#ff9f43", 0.25 + 0.15 * math.sin(ph * 3))

        # ---- particles: spawn ----------------------------------------------------
        def every(key, secs):
            if t - state["spawn"].get(key, 0) >= secs:
                state["spawn"][key] = t
                return True
            return False
        if state["locked"] and every("flame", 0.06):
            emit("flame", random.uniform(8, 100), y + random.uniform(48, 86), vx=random.uniform(-6, 6),
                 vy=random.uniform(-55, -30), life=random.uniform(0.5, 0.9), size=random.uniform(5, 9))
        if sc in ("break", "aibreak"):
            cyc = (age % 5.0)
            if cyc > 3.2 and every("puff", 0.12) and cyc < 4.3:               # exhale
                emit("smoke", 66, y + 70, vx=random.uniform(14, 26), vy=random.uniform(-22, -8),
                     life=1.6, size=3)
            if every("wisp", 0.35):
                emit("smoke", 87, y + 64, vx=random.uniform(-3, 5), vy=-18, life=1.3, size=1.5)
            if sc == "aibreak" and every("bot", 2.6):
                emit("text", random.uniform(8, 30), y + 30, vy=-14, life=2.2, c="#9be7ff",
                     txt=random.choice(["AI", "beep", "boop", "01", "brrr"]), size=8)
        elif sc == "msg" and every("msg", 1.7):
            emit("text", random.uniform(4, 26), y + 54, vy=-22, life=1.6, c="#9be7ff",
                 txt=random.choice(["...", "sent", "ping", "seen", "lol", "brb", "gm"]), size=8)
        elif sc == "code" and every("code", 1.3):
            emit("text", random.uniform(8, 96), 92, vy=-26, life=1.8, c="#6bcb77",
                 txt=random.choice(["{ }", "</>", "01", "fn()", ";", "git", "ship"]), size=8)
        elif sc == "nerd" and every("nerd", 2.0):
            emit("text", random.uniform(8, 96), y + 30, vy=-16, life=1.8, c="#ffd93d",
                 txt=random.choice(["+1", "ok", "=SUM", "A1", "hmm", "ackshually"]), size=8)
        elif sc == "mail" and every("mail", 2.2):
            emit("mail", 100, y + random.uniform(20, 40), vx=-45, vy=random.uniform(-6, 6), life=2.0)
        elif sc == "ai" and every("ai", 0.5):
            emit("spark", random.uniform(6, 98), random.uniform(8, 90), life=0.7, c="#fff3b0",
                 size=random.choice([3, 5, 7]))
        elif sc == "meeting" and every("meet", 6.5):
            emit("text", random.uniform(64, 90), y + 26, vy=-12, life=2.2, c="#cfe3ff",
                 txt=random.choice(["mm-hm", "right", "100%", "noted", "synergy", "circle back",
                                    "great q", "you're on mute"]), size=7)
        elif sc == "sus" and every("sus", 3.0):
            emit("text", 84, y + 20, vy=-10, life=1.6, c="#ffd93d", txt=random.choice(["?", "sus", "hmm"]), size=10)
        elif sc == "cry" and every("tear", 0.25):
            emit("tear", random.choice([34, 50, 70]), y + 60, vx=random.uniform(-12, 12), vy=-20, g=140, life=0.9)
        elif asleep and every("zz", 1.1):
            emit("text", 84, y + 16, vx=5, vy=-12, life=2.0, c=DIM, txt=random.choice("zZ"), size=10)
        if trick == "sneeze" and 0.55 < tp < 0.62 and every("achoo", 1.0):
            emit("text", 52, y + 2, vy=-10, life=1.0, c="#ffd93d", txt="ACHOO", size=9)
            for _ in range(8):
                emit("conf", 60, y + 70, vx=random.uniform(30, 90), vy=random.uniform(-30, 20),
                     life=0.5, c="#bfe3ff")

        # ---- particles: move ---------------------------------------------------
        live = []
        for p in state["fx"]:
            if t - p["t0"] < p["life"]:
                p["x"] += p["vx"] * dt
                p["y"] += p["vy"] * dt
                p["vy"] += p["g"] * dt
                live.append(p)
        state["fx"] = live

        cv.delete("all")
        I = INKC
        for p in live:                                         # behind the body
            if p["k"] == "flame":
                a = (t - p["t0"]) / p["life"]
                r = p["s"] * (1 - a)
                cv.create_oval(p["x"] - r, p["y"] - r * 1.4, p["x"] + r, p["y"] + r,
                               fill=("#ffe66d" if a < 0.3 else "#ff9f43" if a < 0.65 else "#ff5a3c"), width=0)
        if not state["mini"]:
            cv.create_oval(26, 94, 80, 102, fill="#0d0d12", width=0)       # shadow
        ax = 52 + math.sin(ph * 1.3) * 5                                    # antenna
        droop = 10 if sc in ("cry", "stare", "doze", "sleep") else 0
        cv.create_line(52, y + 22, ax + droop, y + 4 + droop, fill=col, width=3)
        cv.create_oval(ax + droop - 5, y - 2 + droop, ax + droop + 5, y + 8 + droop,
                       fill=("#ff2d2d" if sc == "angry" else "#ff9f43"), width=0)
        step = math.sin(ph * 5) * 2 if (dancing or trick == "moonwalk") else 0
        cv.create_oval(38, 88 - max(0, step), 54, 98 - max(0, step), fill=col, width=0)   # feet
        cv.create_oval(58, 88 + min(0, step), 74, 98 + min(0, step), fill=col, width=0)
        cv.create_oval(18 - sq, y + 18 + sq, 90 + sq, y + 84, fill=col, width=0)          # body
        if sc in ("meeting", "biz"):                                                       # tie
            cv.create_polygon(48, y + 78, 56, y + 78, 54, y + 83, 58, y + 93, 52, y + 98, 46, y + 93,
                              50, y + 83, fill="#e63946", outline=I)

        # ---- face ---------------------------------------------------------------
        if t >= state["next_blink"]:
            state["blink_until"] = t + 0.13
            state["next_blink"] = t + random.uniform(1.6, 5.0)
        if partying and not asleep:
            eyes, mouth = "star", "grin"
        elif trick == "sneeze":
            eyes, mouth = ("closed", "o") if tp < 0.55 else ("wide", "o")
        if t < state["blink_until"] and eyes in ("normal", "up", "down", "focus", "serious", "half",
                                                   "side", "nerd", "stare", "wide"):
            if eyes == "nerd":
                d_eyes(y, "closed", ph, col, t)
                cv.create_oval(25, y + 29, 59, y + 63, outline=I, width=3)
                cv.create_oval(59, y + 37, 80, y + 58, outline=I, width=3)
            else:
                d_eyes(y, "closed", ph, col, t)
        else:
            d_eyes(y, eyes, ph, col, t)
        if state["night"] and not asleep and eyes not in ("shades", "star", "heart", "money"):   # eye bags
            cv.create_arc(31, y + 54, 53, y + 66, start=200, extent=140, style="arc", outline="#4a5573", width=2)
            cv.create_arc(63, y + 52, 75, y + 60, start=200, extent=140, style="arc", outline="#4a5573", width=2)
        d_mouth(y, mouth, ph, t)

        # ---- props ----------------------------------------------------------------
        if sc in ("break", "aibreak") and not rx:                            # cigarette
            cyc = age % 5.0
            glow = "#ff3b1f" if 2.2 < cyc < 3.2 else "#ff9f43"
            cv.create_line(58, y + 69, 66, y + 68, fill="#e8a25c", width=5)
            cv.create_line(66, y + 68, 84, y + 65, fill="#ffffff", width=5)
            cv.create_oval(83, y + 62, 89, y + 68, fill=glow, width=0)
        if sc == "sleep" or sc == "doze":                                   # nightcap
            cv.create_polygon(26, y + 30, 78, y + 26, 92, y + 44, 70, y + 12, 44, y + 12,
                              fill="#4d6bff", outline=I, smooth=True)
            cv.create_oval(86, y + 40, 98, y + 52, fill="#ffffff", outline=I)
        if sc == "meeting":                                                  # headset + mic
            cv.create_arc(16, y + 6, 92, y + 70, start=20, extent=140, style="arc", outline=I, width=4)
            cv.create_oval(10, y + 34, 24, y + 56, fill="#2b2d42", outline=I, width=2)
            cv.create_line(17, y + 54, 22, y + 72, 40, y + 76, fill=I, width=3, smooth=True)
            cv.create_oval(38, y + 72, 46, y + 80, fill="#2b2d42", outline=I)
            if int(t * 1.2) % 2:
                cv.create_oval(88, 4, 96, 12, fill="#ff3b3b", width=0)      # REC dot
        elif dancing:                                                        # headphones
            cv.create_arc(16, y + 6, 92, y + 70, start=20, extent=140, style="arc", outline=I, width=4)
            cv.create_oval(10, y + 34, 24, y + 56, fill="#c77dff", outline=I, width=2)
            cv.create_oval(84, y + 34, 98, y + 56, fill="#c77dff", outline=I, width=2)
        if sc == "msg" and not partying:                                     # phone + thumbs
            cv.create_rectangle(4, y + 58, 24, y + 90, fill="#2b2d42", outline=I, width=2)
            cv.create_rectangle(7, y + 62, 21, y + 84, fill="#9be7ff", width=0)
            tap = int(ph * 3) % 2
            cv.create_oval(16, y + 70 + (3 if tap else 0), 26, y + 80 + (3 if tap else 0), fill=col, outline=I)
            cv.create_oval(2, y + 76 - (3 if tap else 0), 11, y + 85 - (3 if tap else 0), fill=col, outline=I)
        if sc == "code" and not partying:                                    # keyboard
            cv.create_rectangle(22, 90, 86, 100, fill="#2b2d42", outline=I, width=2)
            k = int(ph * 6) % 7
            cv.create_rectangle(26 + k * 8, 92, 32 + k * 8, 98, fill="#6bcb77", width=0)
        if sc == "mail":                                                     # sweat drop
            dy = (ph * 6) % 14
            cv.create_polygon(86, y + 22 + dy, 82, y + 30 + dy, 86, y + 34 + dy, 90, y + 30 + dy,
                              fill="#9be7ff", outline=I, smooth=True)
        if sc == "angry" or rx == "angry":                                   # anger vein
            for a0 in (0, 90, 180, 270):
                cv.create_arc(74, y + 12, 90, y + 28, start=a0 + 20, extent=50, style="arc",
                              outline="#ff2d2d", width=3)
        if rx == "wave" or trick == "flex":                                  # a little hand
            hx, hy = 92 + math.sin(ph * 6) * 4, y + 38 + math.cos(ph * 6) * 3
            cv.create_oval(hx - 6, hy - 6, hx + 6, hy + 6, fill=col, outline=I, width=2)
            if trick == "flex":
                cv.create_oval(6, y + 34, 18, y + 46, fill=col, outline=I, width=2)
        if sway:
            cv.move("all", sway, 0)

        # ---- particles: draw ----------------------------------------------------
        for p in live:
            a = (t - p["t0"]) / p["life"]
            k_ = p["k"]
            if k_ == "conf":
                cv.create_rectangle(p["x"], p["y"], p["x"] + 4, p["y"] + 4, fill=p["c"], width=0)
            elif k_ == "smoke":
                r = p["s"] + a * 9
                cv.create_oval(p["x"] - r, p["y"] - r, p["x"] + r, p["y"] + r, width=0,
                               fill=mix("#e6e8ef", "#6a6f80", a), stipple=("gray50" if a > 0.45 else ""))
            elif k_ == "text":
                cv.create_text(p["x"] + math.sin(a * 6) * 3, p["y"], text=p["txt"], fill=p["c"],
                               font=(F, fs(p["s"]), "bold"))
            elif k_ == "spark":
                r = p["s"] * math.sin(a * math.pi)
                cv.create_polygon(p["x"], p["y"] - r, p["x"] + r * .3, p["y"] - r * .3, p["x"] + r, p["y"],
                                  p["x"] + r * .3, p["y"] + r * .3, p["x"], p["y"] + r, p["x"] - r * .3,
                                  p["y"] + r * .3, p["x"] - r, p["y"], p["x"] - r * .3, p["y"] - r * .3,
                                  fill=p["c"], outline="")
            elif k_ == "tear":
                cv.create_oval(p["x"] - 2, p["y"] - 3, p["x"] + 2, p["y"] + 3, fill="#9be7ff", width=0)
            elif k_ == "mail":
                cv.create_rectangle(p["x"], p["y"], p["x"] + 14, p["y"] + 10, fill="#ffffff", outline=I)
                cv.create_line(p["x"], p["y"], p["x"] + 7, p["y"] + 6, p["x"] + 14, p["y"], fill=I)
        k = S * (MINI_SCALE if state["mini"] else 1.0)
        if abs(k - 1.0) > 0.01:
            cv.scale("all", 0, 0, k, k)
            if k < 0.8:
                for item in cv.find_all():
                    if cv.type(item) in ("line", "arc"):
                        try:
                            if float(cv.itemcget(item, "width")) > 2:
                                cv.itemconfigure(item, width=2)
                        except (ValueError, tk.TclError):
                            pass
        root.after(FRAME_MS, draw_mascot)

    def refresh():
        update_scene()
        now = datetime.now()
        today = now.date()
        lbl_date.config(text=now.strftime("%a %d %b"))
        st = eng.streak(today)
        lbl_streak.config(text="streak: %d day%s" % (st, "" if st == 1 else "s") if st else "no streak yet")
        act = eng.day_active(today)
        wgoal = data.get("week_goal_hours", DEFAULT_WEEK_GOAL_HOURS)
        wk = eng.week_total(today)
        tgt = eng.day_target(today)
        lbl_goal.config(text="Week %s / %gh   Today %s / %s" % (fmt_short(wk), wgoal,
                                                                 fmt_short(act), fmt_short(tgt)))
        set_bar(bar_goal, wk / (wgoal * 3600) if wgoal else 0)
        lvl = eng.level()
        lo, hi = level_floor(lvl), level_floor(lvl + 1)
        lbl_xp.config(text="Lv %d  %s   %d / %d XP" % (lvl, level_title(lvl), data["xp"], hi))
        set_bar(bar_xp, (data["xp"] - lo) / (hi - lo))
        if eng.s:
            lbl_timer.config(text=fmt_hms(eng.s["clocked_sec"]),
                             fg=CAT_COLOR[NEUTRAL] if state["paused"] else INK)
            pbtn.config(text="RESUME" if state["paused"] else "PAUSE")
            if not pbtn.winfo_ismapped():
                pbtn.pack(side="left", padx=(px(6), 0))
            btn.config(text="CLOCK OUT", bg=CAT_COLOR[DISTRACT], activebackground="#ff9a9a")
            apps, label = eng.s["apps"], "THIS SESSION  (click an app to re-sort)"
            if state["paused"]:
                lbl_now.config(text="paused %s, not counting" % fmt_short(eng.s.get("paused_sec", 0)))
            elif state["meeting"]:
                lbl_now.config(text="in a meeting, counting")
            elif state["mood"] == "idle":
                lbl_now.config(text="AI running, still counting" if eng.idle_ai else "no input, still counting")
            else:
                cur = eng.last_app or "..."
                lbl_now.config(text="now: %s  (%s)" % (cur, eng.category(cur)) if eng.last_app else "watching...")
        else:
            lbl_timer.config(text=fmt_hms(act), fg=DIM)
            btn.config(text="CLOCK IN", bg=CAT_COLOR[FOCUS], activebackground="#8ee6ad")
            pbtn.pack_forget()
            apps, label = eng.day_apps(today), "TODAY  (click an app to re-sort)"
            lbl_now.config(text="clocked out")
        lbl_list.config(text=label)
        if eng.s:
            mini_timer.config(text=fmt_hms(eng.s["clocked_sec"]),
                              fg=CAT_COLOR[NEUTRAL] if state["paused"] else INK)
            mini_btn.config(text="RESUME" if state["paused"] else "PAUSE",
                            bg=CAT_COLOR[FOCUS] if state["paused"] else CAT_COLOR[NEUTRAL])
        else:
            mini_timer.config(text=fmt_hms(act), fg=DIM)
            mini_btn.config(text="CLOCK IN", bg=CAT_COLOR[FOCUS])
        top = sorted(apps.items(), key=lambda kv: -kv[1])[:5]
        for i, row in enumerate(rows):
            if i < len(top):
                app, sec = top[i]
                row["app"] = app
                row["dot"].config(fg=CAT_COLOR[eng.category(app)])
                row["name"].config(text=app)
                row["time"].config(text=fmt_short(sec))
            else:
                row["app"] = None
                row["dot"].config(fg=BG)
                row["name"].config(text="")
                row["time"].config(text="")

    def tick():
        mono = time.monotonic()
        last = state["last_tick"]
        state["last_tick"] = mono
        if not eng.s or state["paused"]:
            state["meeting"] = eng.in_meeting = False
        if eng.s and state["paused"]:
            gap = (mono - last) if last else 1.0
            if gap > 5:
                eng.log_gap(eng.s, datetime.now() - timedelta(seconds=gap), gap,
                            "stall_paused" if gap <= MAX_GAP_SEC else "sleep_dropped")
            eng.add_paused(gap if gap <= MAX_GAP_SEC else 0.0, datetime.now())
        elif eng.s:
            gap = (mono - last) if last else 1.0
            dt = gap if gap <= MAX_GAP_SEC else 0.0   # only a long gap (PC asleep) is dropped
            exe, title = get_foreground()
            app = resolve_app(exe, title)
            idle = get_idle_seconds()
            now = datetime.now()
            # Meeting: the call is in front, or open in any window, or was a moment ago and sound is still coming
            hard = app in MEETING_APPS or any_meeting_window()
            if hard:
                state["meet_hard"] = state["meet_seen"] = mono
            elif mono - state["meet_seen"] < 180 and mono - state["meet_hard"] < 1200 \
                    and state["lvl_avg"] > 0.015:
                state["meet_seen"] = mono
            state["meeting"] = eng.in_meeting = app != "__idle__" and (hard or mono - state["meet_seen"] < 20)
            if state["meeting"] and idle >= IDLE_AFTER_SEC:
                idle, app = 0.0, "Google Meet" if app not in MEETING_APPS else app   # listening is working
            if gap > MAX_GAP_SEC:
                eng.log_gap(eng.s, now - timedelta(seconds=gap), gap, "sleep_dropped")
            if dt > 5:                         # app stalled while clocked in: count it as idle time
                eng.log_gap(eng.s, now - timedelta(seconds=dt), dt,
                            "stall_ai" if eng.last_app in AI_APPS else "stall")
                events = eng.tick(dt - 1.0, "__idle__", IDLE_AFTER_SEC, now)
                if abs(eng.idle_run - (dt - 1.0)) < 0.01:
                    eng.idle_start = None      # already logged as a stall, don't log it twice
                events += eng.tick(1.0, app, idle, now)
            else:
                events = eng.tick(dt, app, idle, now)
            if app == "__idle__" or idle >= IDLE_AFTER_SEC:
                state["mood"] = "idle"
            else:
                state["mood"] = eng.category(eng.last_app) if eng.last_app else "neutral"
            handle(events)
        refresh()
        root.after(1000, tick)

    def on_close():
        if eng.s:
            eng.clock_out(datetime.now())
        save_data(data)
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    refresh()
    set_mini(data.get("mini", False))
    draw_mascot()
    listen()
    tick()
    if probe_note():
        root.after(2500, lambda: speak(probe_note()))
    root.mainloop()


if __name__ == "__main__":
    run_ui()
