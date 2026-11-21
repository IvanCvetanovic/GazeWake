# GazeWake - user guide

GazeWake shows a recorded walk on one timeline: the video of the eye tracker with the point where the person looked, the route on a map, and signals such as heart rate or air temperature. Everything runs on your own PC. Nothing is uploaded. Only if the owner of the PC switches on the optional Live part (see the section *Live sensors*) does GazeWake open connections of its own, and then only to devices that the owner configured on the local network. (A program that the owner installs for the optional Face part is a separate program that GazeWake starts but cannot control; see the section *Face-movement numbers*.)

## What you need
- Windows 11 and a web browser (Microsoft Edge or Chrome).
- Python 3.11 or newer from python.org. During the installation tick **"Add python.exe to PATH"**. You need nothing else.
- The eye-tracker exports as they come from the eye tracker's cloud ("Timeseries Data + Scene Video", a zip file per recording). Do **not** unpack them.
- All files on **this PC** (a normal drive such as `C:` or `D:`). GazeWake does not open folders on the network (names that start with `\\`): Windows would contact the other computer. Copy the recordings to this PC first.
- Optional, for the heart rate, steps, air temperature and so on: the study database, an SQLite file that is called `urban_heat.sqlite` by default. GazeWake finds it by itself when it lies in the usual place next to the data folder (`database\build\urban_heat.sqlite`).

## Start
1. Double-click **`Start_GazeWake.bat`**. A black window opens and stays open while GazeWake runs. **Close it to stop GazeWake.**
2. The first time, a window asks for the **folder with your recordings**. Choose the folder that contains the zip files (it may contain many folders). GazeWake remembers it. To choose another folder later, start it with `--choose-folder` (for example in a shortcut: add it after the file name).
3. Your browser opens the viewer. If you have several recordings, you first see a list; click one.

Instead of the folder window you can **drag** the folder with your recordings (or one recording, a zip file) onto `Start_GazeWake.bat`. GazeWake then uses it and says so.

Only one GazeWake can run at a time. If you start it a second time, the new window says "GazeWake is already running" and stops. Go back to the window that is already open (the black window and its browser tab). If you cannot find them, close the other black window and start GazeWake again. Closing a GazeWake window, or a crash, frees the place at once.

If something is wrong, the black window says what and what to do, in plain words.

## The screen
- **Top left, the video** with a yellow circle where the person looked (a ring during a fixation, a short tail shows where the eyes came from). The buttons *Gaze* and *Trail* switch these on and off. A click on the picture plays or pauses (not while you are drawing or changing an area in the tab *Areas*).
- **Top right, the map** with the walked route and a dot for where the person was at this moment. A click on the route jumps to that moment. *Colour the route by* paints the route by a signal, for example the air temperature. *Show map background* loads street maps from OpenStreetMap: it needs internet and tells OpenStreetMap which area you look at, so it is **off** until you switch it on.
- **Below, the signals** (heart rate, air temperature ...) and under them the lanes: *fixations*, *saccades*, *blinks* and your own *annotations*. A red line marks the moment shown in the video. The grey-blue band is the walk itself. If your window is quite low, the page scrolls so that the notes lane is never cut off.
- **Top, a bar** with the name and the start time of the recording and three buttons on the right: *About the alignment* (how well the clocks of the devices line up, and what that means for the numbers), *Messages* (what GazeWake has told you so far; a small number on the button counts warnings and errors you have not looked at yet) and *Keyboard* (the shortcuts). A button opens a small panel under the bar. The same button, the **Esc** key or a click anywhere else closes it again.
- **Left, the side panel**: tick the signals you want to see. Point at a name to read how well that signal lines up in time with the video. *Jump to the hottest minute* moves to the warmest minute of the walk (minutes while the air sensor was still warming up are not counted). Under *Analysis* are the button *Open the analysis tools* and the link *Compare all walks* (see below).
- **Right, the analysis panel** (key **M**; it comes back as you left it): the tabs *Metrics*, *Gaze*, *Alignment*, *Areas*, *Statistics*, *Clap* and *Survey* (and *Stimulus*, *Live*, *Voice* and *Face* when the owner of the PC has switched those optional parts on). On a window narrower than about 1600 pixels the side panel folds away while the analysis panel is open (you can open it by hand), and comes back when you close the analysis panel.
- **Bottom, the playback bar**: play/pause, one frame back or forward, one second back or forward, speed, and the long bar for the whole recording.

## Keys
| Key | What it does |
|---|---|
| Space | play / pause |
| Left / Right | one frame back / forward (Shift: one second) |
| Up / Down | change the speed (0.25x, 0.5x, 1x, 2x) |
| Home / End | start / end of the recording |
| G | gaze circle on / off |
| S | sound on / off (off until you switch it on) |
| M | analysis panel open / closed (Escape closes it when it has the focus) |
| Mouse wheel over the signals | zoom in time; Shift + wheel (or the middle mouse button) moves the window; double-click shows everything |
| Shift + drag over the signals | mark a stretch of time |

Inside the tab *Survey* the arrow keys, Home, End, Page Up, Page Down, Delete, the digits and the letters A, G and S belong to the form (they choose an answer or type into a box) and do not reach the video or your notes; **M**, Escape and Tab work as before.

## Sound
The scene video can carry sound: the eye tracker's microphone, if it was switched on when the walk was recorded. A recording made without the microphone is silent. The sound is **off** when GazeWake starts. Press **S**, or click the button **Sound**, to hear it; press **S** again to switch it off. The sound can hold the voices of passers-by. It is personal data like the picture: use headphones when other people are near, and do not play recordings to others without the participants' agreement (see *Your data*). To look for the hand clap that marks the start of a walk, see *Finding the clap*.

## Annotations - your own notes on the timeline
- Press **A** to put a mark at the moment shown. **Shift+A** marks a stretch of three seconds (or the stretch you marked). You can also drag on the annotation lane to mark a stretch.
- Click a note to select it. Double-click (or Enter) to change its text; drag it to move it, drag its ends to change its length; **Delete** removes it. **Ctrl+Z** undoes, **Ctrl+Y** redoes.
- Keys **1 to 9** give the selected note a label from your label list (the button *Labels* changes the list), or add a labelled mark when nothing is selected.
- Notes are saved automatically (the lane says *saved*) in a small file in `%LOCALAPPDATA%\GazeWake\annotations`, one per recording. The file name does not reveal who the recording shows.
- If the same notes are changed somewhere else (for example the file was copied in by hand), GazeWake does not overwrite them: it merges your changes with the newer notes, tells you so, and saves the result.
- If GazeWake was closed or restarted, the old browser tab is out of date. It says so and offers *Save a copy* (a CSV of the notes you made in this tab, so nothing is lost). Close the tab and open GazeWake again. A quick reload right after a change keeps the change; if saving fails the browser asks before you leave the page.
- *Save notes* and *Save table* download two spreadsheets: your notes, and the table of the signals minute by minute with your notes beside them. The comparison CSV, *Download segments (CSV)*, *Download area numbers (CSV)*, the tables of the tab *Statistics* and the two files of the tab *Survey* work the same way. All of them are comma-separated files: with a German or Austrian Excel use *Data > From Text/CSV* (a double-click puts everything into one column; the tab *Statistics* also offers a semicolon style for that Excel). Your **browser** saves them, in its download folder (usually `Downloads`), not in a folder that GazeWake chooses. The table holds heart rate and times of a real person: if your Downloads folder is copied to the cloud (for example by OneDrive), move the files to your protected project folder and delete them from Downloads.

## Analysis tools - the numbers behind the walk (key M)
Everything in this panel is **descriptive**: it counts and averages what was recorded. It does not say why something happened. (The tab *Statistics* also compares walks, with care: see its section below.)

**Metrics.** Choose the stretch in the list at the top of the tab: *The walk* (the part of the grey-blue band that lies inside the recording; if the walk lies wholly outside the recording, for example after a wrong shift of the phone GPS, the entry says so and the whole recording is used, with a note), *Whole recording*, *Selected span* (what you marked with Shift + drag), or any of your annotations (a note without an end counts for its first five seconds). The numbers appear in groups:
- *Eye movement*: fixations (how many, how long, per minute), saccades, blinks (how many, per minute), how much of the time the glasses were worn, the pupil size and where the gaze was in the picture. Moments of blinking are left out of the pupil size and the gaze position (the eye tracker still lists a position during a blink, but it means nothing). A rate is left empty for a stretch shorter than five seconds, and when the export has no table of that event at all (a note says so). "0 per minute" is a real answer.
- *Route*: distance and mean and highest speed from the phone's GPS. Parts where the GPS had gaps are not counted, and the line *Coverage* tells how much of the stretch had a position. GPS noise can make the distance too long and the highest speed too high; a GPS point at 0, 0 (what a phone reports without a position) is ignored.
- *Signals*: for every signal the mean, lowest and highest value and how much of the stretch had values.
- *Copy as text* puts the numbers on the clipboard, *Download segments (CSV)* saves one row for the recording, the walk and each of your annotations (the file is saved by your **browser**, see *Your data*).

**Gaze.** A heat map of where the person looked **in the camera's field of view**. The camera turns with the head, so this is **not** a position on the street. The scale is in samples or in a share of the placed samples; the dots show the fixations (on or off). Only the moments when the glasses were worn, the eyes were open and found, and the gaze fell inside the picture are placed; the sentence above the picture says how many of all the gaze samples that is.

**Alignment.** The clocks of the devices are not exactly the same. For each source (wristband, air sensor, weather station, phone GPS, the map route, and any extra file) you can move its data later (+) or earlier (-) on the timeline by 1 or 10 seconds, or by a number you type. The eye tracker itself cannot be moved: the video, the gaze and the events are one clock. A shift is **a guess until you have confirmed it**; it is saved with the recording, shown in the notes under *About the alignment* (top bar), and used in the Metrics numbers, the comparison and the table export. *Reset* removes it. The table export shows the value in force in the **middle** of each minute, so a per-minute signal moved by +30 s stays on its row and +31 s moves it one row on. The speed line from the phone moves together with the map route, not with the other phone values. A shift saved for a recording applies to every copy of that recording in the list. In the table export a signal with long steps (for example one value every 10 minutes) fills every row it covers. If a clap was heard by the eye tracker and recorded as a movement by another device, the tab *Clap* can work out the shift to type here (see *Finding the clap*); it never applies one. If a second device's movement file exists, the clap search can also put a **suggested** shift into this tab as a row with **Use this** and **Dismiss** (see *Files that wait for you*); it is saved only when you press **Use this**.

## Areas of interest - counting gaze points inside a shape you draw (tab *Areas*)
The tab **Areas** (key **M**, fourth tab) lets you outline a part of the picture, for example a shop window or a sign, and counts the gaze points that fall inside the outline, for the walk or any stretch you pick. You draw the outline yourself; GazeWake does not find objects by itself.

**Read this first.** These numbers rest on a match between the gaze position and the camera picture that has not yet been checked on real recordings, so they may be off by some distance. A small outline is more affected by that than a large one. The numbers say where gaze points fell on the camera picture. They do **not** say that the person saw, noticed or thought about what is inside the outline (see *What the numbers do not mean*, below).

### Draw an area
1. Pause the video on a picture where the thing you want to outline is clearly visible.
2. Press **New area**. Click the corners of the shape on the picture, 3 to 24 of them, one after the other. A mouse, a pen or a finger will do. **Backspace** (or the button *Remove last corner*) takes back the last corner.
3. Press **Finish** (or **Enter**). The area gets the name "Area 1", "Area 2" ... and a colour. Change the name in the box *Name* (name it by what it is, for example "shop window", not by who is there) and the colour in the list *Color*. **Escape** (or *Cancel drawing*) throws the corners away.
4. The outline is drawn on the video. The picture you started clicking on is now a **keyframe** of the area.

While you are drawing, or while an area is chosen for changing, a click on the picture no longer plays or pauses the video: use the space bar or the play button. Press **Escape** to stop changing the area. While a new shape is being drawn, **Enter** (finish) and **Escape** (cancel) work wherever the keyboard focus is, except in a box where you type, but **Backspace** (take back the last corner) works only when the picture has the focus: click on the picture first. All corners of one shape are placed on **one** picture, the one that showed when you clicked the first corner. If you step to another picture in between, GazeWake refuses the next corner and says so; **Finish** then makes the first keyframe at the picture of the first corner.

### Keyframes - making the outline follow the thing
The camera turns with the head, so a shop window moves across the picture. You tell GazeWake where the outline is at some moments (the **keyframes**); between two keyframes GazeWake moves every corner in a straight line. Choose the area in the list first.
- **Move a corner.** Step to another picture (arrow keys), then drag a corner of the outline on the video. That picture becomes a keyframe.
- **Same shape for the whole stretch** gives the area the shape you see on the screen for the whole stretch chosen in the list *Stretch of the recording for the numbers*: it **replaces the keyframes you set inside that stretch** by two, one at each end, and the area then exists, and counts, for all of it. **Choose a short stretch first** (for example one you marked with Shift + drag in the signals): with *The walk* or *Whole recording* chosen the area would exist for all of it. *Undo* takes the change back. Use it when the thing stays in the same place in the picture for the whole stretch, for example while the head is still.
- **Add keyframe here (copy nearest shape)** makes the picture on the screen a keyframe. If the area does not exist at this picture, its nearest shape is drawn dashed, with handles you can drag.
- **Previous keyframe** and **Next keyframe** jump to the pictures where you set the outline. **Remove this keyframe** takes one away.
- **How many keyframes?** A steady stretch needs only a few. A fast turn of the head moves the whole picture quickly and needs many keyframes close together, because between two far-apart keyframes the outline moves in a straight line and may cut the corner. Nobody has measured how fast a turn is too fast, so look at the outline while you play the video, and add keyframes where it slips off. The tab shows how much of the room for areas is used. Roughly 8,000 keyframes of a four-cornered area fit in the file for all areas together (arithmetic from the size limit, not a measurement).

### Where the area exists, and leaving the picture
An area exists **only from its first to its last keyframe**. Before the first and after the last it is not counted. This is on purpose: the numbers cover only the time you outlined.
- **To make the area last longer**, go to a later picture and press *Add keyframe here*.
- **To make it leave the picture and come back**, there are two ways. After its last keyframe: go to the picture where it is back and press **Area comes back here** (the area is then absent between its last keyframe and this picture). Inside a stretch it already has: add a keyframe at the picture where it is back, then go to the last picture where it is still visible and press **Area leaves the picture after this frame**. It stays away until the next keyframe.
- An area with only **one** keyframe exists for 0 seconds. The tab says "defined at one moment only": add a second keyframe or press *Same shape for the whole stretch*.

### Delete, undo, save
- **Delete area** removes the chosen area. **Undo** and **Redo** (buttons in the tab) take back or repeat your changes; the keys Ctrl+Z and Ctrl+Y belong to the annotations, and **Delete** and the number keys belong to the annotations too.
- Changes are saved by themselves, a moment after your last change, in a small file next to your annotations. The tab says *Saving ...*, *Saved* or *Could not save*. If the connection failed, GazeWake keeps trying by itself and *Try again* tries at once. If GazeWake refused the areas as they are (for example, they are too large), it does not send them again until you change something or press *Try again*, and the sentence says what to change. If it says *Saved elsewhere*, the areas were changed in another GazeWake window: the newer areas have been loaded and your latest changes are kept aside, and you can press *Put my changes back* or *Leave them out*.
- Colours are a setting of your browser. They are not saved with the areas and are not in the CSV file.
- Limits: at most 30 areas, 3 to 24 corners each, and a size limit for the whole file (about 900,000 bytes). If you reach one, the tab says which and what to remove. Areas are tied to the picture size of the recording; areas drawn on a picture of another size are not shown or counted, and the tab says so.

### The numbers
Under the editor, choose the stretch (*The walk*, *Whole recording*, the part you selected, or one of your annotations) in a list like the one in the Metrics tab. One block of numbers appears for each area: as columns for up to three areas, as one row per area for more. A short line under them says how many gaze samples the stretch has and how many count. The tab explains each number in a list under the table; in short:
- **Time in view**: seconds of the stretch in which the area exists.
- **Gaze points inside the area**: of the **counted gaze samples while in view** (glasses worn, eyes found, no blink, point inside the picture), those whose gaze point is inside the outline at that moment. The tab also shows this as a share of the in-view samples and as a share of all counted samples of the stretch.
- **Dwell**: the time the gaze points inside stand for, in milliseconds. A hole in the data is not counted as time.
- **Fixations inside the area** (and their total and average time), **fixations while the area is in view**, **time to the first fixation inside** (counted from the later of the start of the stretch and the first moment the area is in view; the tab shows that moment), **visits** (runs of fixations inside, in a row) and **revisits** (visits after the first). A fixation is tested once, at its middle.
- A line says when a zero must not be read as "never": the area may not be in view in this stretch, or exist at one moment only.
- Samples taken during blinks are not counted, even when the yellow dot is inside the outline.

*Copy as text* puts the numbers on the clipboard.

### The CSV file
**Download area numbers (CSV)** saves one row for each stretch (the whole recording, the walk and each annotation) and each area. The first eleven columns are those of *Download segments (CSV)*, so that the two files line up. The other columns carry GazeWake's own names (`hit_samples`, `share_of_view_in_area`, `dwell_ms` ...), which are **not** the names of the `aoi_metrics.csv` of Pupil Cloud, because several definitions differ: do not compare the two files column by column. After the table the file has one empty row and a list of what the columns mean. A program that reads the file as a table stops at the empty row; a spreadsheet shows the list below the table. Use *Data > From Text/CSV* in a German or Austrian Excel, as for the other CSV files.

Your **browser** saves the file, in its download folder (usually `Downloads`). It describes a real walk and holds the names you gave your areas and the texts of your annotations: if your Downloads folder is copied to the cloud, move the file to your protected project folder and delete it from Downloads.

### Where the gaze points inside an area fell
The last box of the tab shows, for one area, a heat map of where on the **camera picture** its gaze points lay. The camera turns with the head, so this is a picture of the camera's field of view, not a position on the street.

### What the numbers do not mean
- A gaze point inside an outline is a **position on a camera picture**. It does not say that the person saw, noticed, remembered or thought about what is there, and GazeWake never says that the person "looked at" something.
- The match between the gaze position and the picture has not been checked on real recordings. The numbers may be off by some distance; do not read exact edges into them.
- The numbers depend on **how you drew**. Two people who outline the same sign get different numbers, and an outline between two keyframes is a straight-line guess.
- A zero is not always "the gaze never came near it": the area may not exist in that stretch, or the glasses were off, or the eyes were closed or not found.
- Where two areas overlap, a gaze point inside both is counted by both. On the shared edge of two areas that move, a point may be counted by neither or by both.
- The numbers are counts. This tab does no statistics on them. The area numbers are in the long table of the tab *Statistics*, but they are not compared there: only the eye, route and signal numbers are.

### If something goes wrong
| Message or problem | What to do |
|---|---|
| The tab says "No video is shown" | open the recording in the viewer; the numbers work without the video, drawing needs it |
| The tab says "The drawing tools could not start" | reload the page (F5); the numbers still work |
| The tab says the areas were drawn on a picture of another size | draw them again; the old ones stay in the file until you save new ones |
| "This stretch is too long for the areas drawn" | choose a shorter stretch or use fewer areas |
| The tab says "Saved elsewhere" | the areas were changed in another GazeWake window; press *Put my changes back* or *Leave them out* |
| The tab says this GazeWake window was closed or restarted | your changes stay in the tab until you close it; close it and open GazeWake again |
| The outline slips off the thing between keyframes | add keyframes where it slips (a fast turn of the head needs many) |

## Statistics and export - tables for R, SPSS and Excel, and a careful comparison of walks (tab *Statistics*)
The tab **Statistics** (key **M**, fifth tab) does three things: it shows how the values of one walk are spread, it compares walks with each other, and it makes tables of the numbers of your walks that you can open in R, SPSS or Excel. It never changes a recording, a note or a time shift, and it saves nothing by itself.

**Read this first.**
- The tab is built and tested on made-up recordings only. Nobody has tried it on a real recording, and it says nothing about your study. Eye and route numbers are those of the *Metrics* tab, and the numbers of your areas rest on the same unchecked match between gaze position and camera picture (see *Areas of interest*).
- **No p-value is shown.** That is on purpose, and you cannot switch it on in the tab. With a handful of walks the smallest p-value the test could ever give is large (for example 0.0286 for two groups of four walks), and a p-value next to so few walks is easily over-read. What you get instead is the size of the difference, how uncertain it is (an interval) and an effect size. The section *What a handful of walks can and cannot say* explains. Turning p-values on is a decision for the owner of the study and a change by the person who maintains GazeWake.
- The intervals are computed by GazeWake. They have **not** been checked against R or another statistics program; the tab says so under every comparison.
- The files have not been opened in Excel on the project PC, and the R script and the SPSS syntax in the zip file have not been run in R or SPSS (they say so in their first line).
- **Walks of the same person are not independent of each other.** If a person walked more than once, there are fewer independent walks than rows. GazeWake warns you when the folder names show a repeated person; for other folder layouts it cannot know.

### This walk
The first section shows one table for the stretch you choose in the list *Stretch for the numbers* (the same choices as in the Metrics tab: the walk, the whole recording, a selection, or one of your marks). For every signal (heart rate, air temperature, an extra file ...) one row:
- **Values**: how many values the signal has in the stretch. **Missing**: how many were empty and are left out. **Covers**: the share of the stretch covered by values, by time (as in the Metrics tab).
- **Mean**, **SD** (the spread; it needs at least two values), **Median**, **Q1** and **Q3** (the quartiles), **Lowest** and **Highest**.
- The quartiles are worked out the way R (its default) and the Excel function QUARTILE.INC do it, so these three give the same numbers. Other programs may use another rule when there are few values.
- For a signal with one value per minute the mean counts each minute by how much of it lies inside the stretch, while SD, median and quartiles count each minute once; a sentence under the table says so.
- There is no interval for a mean inside one stretch: neighbouring minutes of one walk are not independent of each other.
Under the table are the eye and route numbers of the same stretch.

### Compare walks
Use this when you want to know how two groups of walks differ (for example two routes, or two times of day), or two conditions in the same walks (for example the same route walked twice). **Every walk counts once**: each walk gives one number for each measure, and the walks are compared with each other. Minutes and gaze points of different walks are not counted as if each were a walk of its own, because neighbouring minutes of one walk are alike and would make a difference look more certain than it is.
1. **How are the walks grouped?** *Two groups of walks* (each walk goes into group A, into group B, or stays out), or *Pairs of walks* (each pair has one walk for A and one for B; *Add a pair*, *Remove*). Do not put the same person in a group twice if you can help it.
2. **Which part of each walk gives its number?** *The whole walk* (the walk as the Metrics tab counts it when you choose no stretch), or *Only the marks with one label* (for example every mark you called "shade"). For the second, press *Look up the labels of your marks* (it opens every recording, one after the other) and choose a label. Capitals and extra spaces are ignored; spelling differences are not, so the same label must be typed the same way in every walk.
3. **Which walks.** Choose them in the list. Up to 40 walks (a pair counts as two).
4. **Measures to compare.** Choose the measures you planned to compare, at most 12; the more you compare, the more likely it is that one of them differs by chance. When several are compared, GazeWake takes that into account for the p-values it could show (Holm's method); it cannot take into account measures you looked at before or elsewhere. Every signal of the walk also offers its mean. A measure that cannot be worked out from the stretches of a walk by one fixed rule (a median, a spread, the pupil, the gaze position, the top speed) is listed as "not compared here (see the files)": its numbers are in the downloads.
5. Press **Compare**. GazeWake opens every walk you chose, one after the other (**Cancel** stops it). If you change a choice afterwards, the result is marked as out of date.

**How a walk's number is made.** For *The whole walk* it is simply the walk's number. For marks with one label, the marks of a walk are combined by one fixed rule, so that the number does not depend on how the walk was cut: counts and distances are added up; a rate is the total count divided by the total minutes (30 per minute for 1 minute plus 40 events in 2 minutes is 70 in 3 minutes, 23.33 per minute, not 25); a mean duration is weighted by the number of events; a signal mean by the time that had data.

**Reading the result.** First, the box **Check this before you read the numbers** lists anything that makes the numbers weaker: a person with more than one walk, a walk that could not be opened, a label that a walk does not have. Then one card for each measure: the tier in words (*Values only*, *Size of the difference, no p-value*, *Size of the difference, with an exploratory p-value*), the number of walks, mean, SD, median, lowest and highest of each group, the **difference (A minus B)** with its **95 % interval**, the **effect size** with its interval, and the value of each walk in the order you chose them. "A minus B" means that a positive difference is one where A is higher.
- The **interval** is the range of differences that fits the numbers of these walks. A wide interval means that these walks say little about the difference. Do not take an interval that stays on one side of zero as a verdict either: with a handful of walks the interval itself is uncertain.
- The **effect size** (Hedges' g; for pairs the same correction applied to the differences) is the difference measured in units of the spread of the walks. GazeWake gives it as a number and does not label it with a word; that is for you to judge.
- For two groups GazeWake assumes that both groups vary equally (one pooled spread); the tab states this. With only 2 pairs only the plain effect size (d) is shown, because there are too few walks for the correction.
- If every walk gave the same value there is no spread to measure against, so no interval and no effect size are given.
- A difference between walks may come from the weather, the route, the time of day or the people, not only from what you compare. These numbers do not show why walks differ. A signal such as skin temperature is a reading of that sensor: a rising level may come from sweating to cool down, from a slope or from the sun on the sensor, and it says nothing about how the person was doing.

### What a handful of walks can and cannot say
GazeWake can give an exact p-value (it tries every way to split the walks into the two groups, or to flip the sign of each pair's difference). But the smallest p-value that is possible depends only on the number of walks, not on the data. Examples:

| Walks | Smallest p-value that can ever come out |
|---|---|
| 3 and 3 | 0.1 |
| 4 and 4 | 0.0286 |
| 5 and 5 | 0.00794 |
| 5 pairs | 0.0625 |
| 6 pairs | 0.0312 |
| 8 pairs | 0.00781 |

So with 3 and 3 walks no data, however clear, can ever give a p-value below 0.1. This is why the tab shows **no p-value** unless the smallest possible one is at or below a limit that the maintainer has set (the recommended limit is 0.01, which is reached with 8 pairs, or 5 and 5 walks, and a few other sizes; the limit is set to zero for now). In the card the sentence says what applies, for example "No p-value is shown: p-values are switched off. With 4 and 4 walks the smallest p-value this exact test could give is 0.0286." When a p-value is shown one day, it is labelled **p (exploratory)**, comes with that smallest possible p-value, and is adjusted when several measures are compared. It is a rough guide, not a verdict, and it assumes that the walks are independent.

A made-up example: five pairs of walks gave, for walk A minus walk B, these differences in fixations per minute: 2, 3, 1, 4 and 5. The mean difference is 3 and the 95 % interval is about 1.04 to 4.96; the effect size (g) is about 1.5, with a wide interval of its own. The card would say that the smallest p-value possible with 5 pairs is 0.0625 and show no p-value. The honest reading is: in these five pairs A was higher than B by about 3 on average, and five pairs leave a wide range for the true difference. Whether that is a finding for the study is not for the tab to say.

### Download for R, SPSS and Excel
The third section makes tables of the numbers. **A missing value is an empty cell** (never NA, never -999); the codebook says why a cell can be empty.
- **Long table (CSV)**: one row for each walk, stretch and measure (and area). The easiest table to use in R and for plots.
- **Wide table (CSV)**: one row for each walk and stretch, one column for each measure. The easiest table to use in Excel and SPSS. It has no area numbers (every walk has its own areas); those are in the long table.
- **Codebook (CSV)**: what each column and each measure means, its unit, how it is worked out, when it is empty and whether it can be combined from several stretches.
- **Everything in one zip file**: those three, a `README.txt`, a script for R (`read_in_R.R`) and syntax for SPSS (`read_in_SPSS.sps`). Neither script has been tried in R or SPSS yet: read them first, try them on a copy, and tell the person who maintains GazeWake what needs fixing.
Two groups of buttons: *This walk* (every stretch of the open walk) and *All walks in the list*. The second group is switched on after you press **Open all recordings first**: GazeWake opens each recording, one after the other, with a progress bar (a recording that cannot be opened is listed and appears in the files as one row with the note `not_computed`). You can restrict the files to the walks chosen in the comparison, with their group in a column. At most 40 walks and 200 stretches per walk are in the files; the tab and the README say when something was left out.

**File style.** *Comma and decimal point* is for R, SPSS and most programs. *Semicolon and decimal comma* is for Excel with German or Austrian settings (a comma file tends to land in one column there); the browser saves it with `_excel_de` before the dot. Both are UTF-8 with the marker Excel needs. Neither has been tried in Excel on the project PC: if one opens badly, tell the person who gave you GazeWake which one and how.

**Rows and keys.** There is one row per stretch. For **one number per walk**, keep the rows whose `kind` is `walk` (the walk) or `recording` (the whole recording). `walk_key` is a stable code for a walk: it stays the same in every export, so tables made at different times can be joined by it. `walk_no` is the position in GazeWake's list and changes when recordings are added or removed: do not join by it. `group` is A or B for the walks you put into a group. The word list in the column `flag` (for example `point_mark_5s`, `window_cut`) is explained in the codebook.

**Open them.**
- *The scripts read the files by the names inside the zip file* (`tidy_long.csv`, `walks_wide.csv`, `codebook.csv`). A file you download on its own is saved as `gazewake_tidy_long.csv` and so on: rename it, or change the name inside the script.
- *R.* Put `read_in_R.R` next to the files, set the working directory to that folder, and run it, or read a file yourself: `long <- read.csv("gazewake_tidy_long.csv", fileEncoding = "UTF-8-BOM")` (for the semicolon style `read.csv2` instead of `read.csv`). An empty number cell comes in as NA. Not tried yet.
- *SPSS.* Put `read_in_SPSS.sps` next to the files, make that folder the current one, and run the syntax; it reads the wide table and labels the variables from the codebook. Not tried yet.
- *Excel.* Use *Data > From Text/CSV*, choose the file, check that the file origin is UTF-8 and the delimiter fits the style, then *Load*. A double-click on a comma file in a German or Austrian Excel puts everything into one column; use the semicolon style or *From Text/CSV*. Excel opens at most 1,048,576 rows and 16,384 columns of a sheet and drops the rest of a bigger file; the long table of many walks can be bigger, so use R or SPSS for that. Not tried yet.

By default the files hold the name of each walk as the list shows it (in the study's folder layout the participant folder and the date, otherwise the name of the folder that holds the zip file, which can be a person's name) and the clock times; they never hold a recording id, a file path or a name taken from inside the recording. **Leave out the names of the walks and the clock times** empties the name of the walk and the clock times, numbers your marks, and names imported signal files by position. It does **not** remove what you typed: the names of your marks, the labels of your areas and the column titles of an imported signals file stay in the files. Read them before you share anything. The files describe real walks: your **browser** saves them in its download folder; move them to your protected project folder and delete the downloads (see *Your data*).

### What the numbers do not mean
- A fixation count, a gaze position or a time on an area shows where the eyes pointed, not what the person noticed, understood or liked.
- A sensor value is a reading of that sensor. Wristband, air-sensor and weather values line up with the video only to about a minute.
- GPS distances can be too long and top speeds too high because of GPS noise.
- A comparison of a few walks is a first look. It shows how big a difference is and how uncertain it is; it does not show that the groups differ in general, or why.
- The numbers have not been compared with another program or checked on real recordings.

### If something goes wrong
| Message or problem | What to do |
|---|---|
| "This GazeWake has no statistics tool" | tell the person who set up GazeWake |
| "The list of recordings is empty, so there are no walks to compare" | the folder has no recordings; start GazeWake with the right folder |
| "GazeWake compares at most 40 walks at a time" or "exports at most 40 walks at a time" | choose fewer walks (the comparison), or choose the walks first and use the box for the walks chosen (the files) |
| "... is not compared: ..." | that measure cannot be built from the stretches of a walk by one fixed rule; its numbers are in the files |
| "GazeWake cannot tell from the folder names who made N of the walks" | the recordings are not in the study's folder layout; check yourself that no person is in the comparison twice |
| "Participant P03 has walks in both groups" or "... has 2 walks in group A" | these walks are not independent; use one walk per person if you can |
| "You changed your choices after these numbers were worked out" | press **Compare** again |
| "GazeWake did not answer while it was working out the comparison" | check that the black GazeWake window is still open, then press **Compare** again |
| "The file would be too large" | choose fewer walks |
| "No recording could be opened, so there is nothing to download for all walks" | check the recordings (see *If something goes wrong*, below) |
| The labels of your marks could not be looked up | try again; if it happens again, restart GazeWake |

## Finding the clap - lining up another device's clock with a sound (tab *Clap*)
Some walks start with a hand clap that the eye tracker's microphone heard and that another device, for example a wristband worn on the clapping arm, recorded it as a movement. If you know the time on the other device's clock for that clap and the time of the clap in the video, the difference tells you how far the other device's clock is off. The tab **Clap** (key **M**, sixth tab) looks through the sound track of the recording for short, sharp sounds that **might** be a clap, so that you do not have to listen to the whole walk. You decide by ear, and you type any time shift into the Alignment tab yourself: **the Clap tab changes nothing**. Your time shifts and notes stay as they are.

**Read this first.**
- The tab is built and tested on made-up recordings only. Nobody has tried it on a real recording yet, so it is not known how well it finds a real clap, and it may miss one or list sounds that are not claps.
- The sound tracks of real recordings have uneven time stamps (a dropped piece of sound, for example). The tab says how large the stray is in a search; on the pilot recordings it was up to about 0.1 second in the worst two minutes. A time of the tab can be off by that much, so check by ear and by picture.
- The tab says: "audio-to-video offset of this recording: not measured". The sound and the picture of a recording were stamped by the recording app, and nobody has measured how well the two agree. A clap heard in the sound may be a fraction of a second away from the picture in which the hands meet. If the hands are in the picture, the picture is the better moment.
- The tab reads the sound track of the recording. **It does not play the sound and does not store it.** Only a rough loudness summary (about 200 values a second, in two frequency bands) is passed to the GazeWake program on this PC; it is not designed to be understood as speech, and it is judged and forgotten. A sound track can hold the voices of passers-by and of the wearer, so use the tab only on recordings that you may listen to (see *Your data*).
- It starts only when you press the button.

### Look for the sounds
1. Open the recording and press **M**, then the tab **Clap**.
2. Under *Where to look* choose the first 10 minutes (the usual place for a clap at the start of a walk), 10 minutes around the playhead, the stretch you marked with Shift + drag, or the whole recording (this takes longer).
3. Press **Look for clap-like sounds**. A bar shows how far it is; **Cancel** stops it, and so does leaving the tab. A long stretch is read in pieces of two minutes.
4. The tab lists the sounds that stand out. Each line says when the sound is (the clock time and the time in the video) and how far it stands out, in plain words, for example "a short, sharp sound that stands out by about 24 dB and fades quickly, as a clap might. A knock or a door could sound much the same." A second line says "Clear" or "Weak" and why. At most the 40 strongest are listed; the rest is counted.
5. "No clap-like sound found" is a normal result. It does **not** rule out a clap: the clap may lie outside the stretch, be quiet, or be covered by other sounds. Try another stretch. The first tenth of a second and the last sixth of a second of the chosen stretch are not searched, so choose a little more on both sides if the clap was near an edge.

### Check each sound by ear
1. Put on headphones.
2. Press **Jump** beside a sound. The video moves to 1.5 seconds before the sound.
3. Press **S** to switch the sound on, then play the video at normal speed (**Space**, or the Play button). Other speeds change the sound. This tab never plays sound itself.
4. If it is the clap, press **Use this time** beside the sound. If the hands are in the picture, pause on the picture where they meet and use **Use the moment on screen** instead.

### From a sound to a shift: the calculator
The lower part of the tab works out a number from two times. It works for any other device that shows a clock time for the clap, also one that has no raw file.
1. **Clock time on the other device at the clap**: type it as that device shows it, on a 24-hour clock, for example `10:04:12` or `10:04:12.5`. A 12-hour time with am or pm is refused (write `14:04:12`).
2. **The clock of the other device shows**: the same time zone as the video clock (the list names it; by default it is Europe/Vienna) or UTC. Choose the one the other device uses.
3. **Moment of the clap in the video**: set by **Use this time** beside a sound, or by **Use the moment on screen** (the picture that is showing).
4. **Which device is it?** is optional. It lets the tab call the device by its name and tell you what is saved now for it.
5. The box **Shift to type in the Alignment tab (seconds)** shows the result and a sentence under it. The number is the video's clock time minus the other device's clock time, and it uses the same sign as the Alignment tab: a plus moves that device's data **later** on the timeline, a minus earlier. Example with made-up numbers: the video shows the clap at 10:04:31 and the other device at 10:04:12, so the shift is +19 seconds. The sentence is hedged on purpose: "If both times belong to the same clap, the clock of the other device may be 19 seconds behind the video's clock, so its data would move 19 seconds later."
6. **Copy the number** puts it on the clipboard, and **Open the Alignment tab** takes you there. Type the number into the number field of that device yourself. The number is the **whole** shift: it replaces a shift that is saved already, it is not added to it. A shift is a guess until you have checked that the lines fit.

Times of day carry no date. If the two times were not read at the same clap, on the same day and in the same time zone, the number is wrong, and the tab refuses a difference of more than one hour (3600 seconds), because the Alignment tab cannot hold it.

### A suggestion for the next walks: three claps
This is a suggestion for the study team, not a rule: clap three times with uneven gaps (for example 1 second, then 1.7 seconds), with the arm that wears the other device, with the hands in view of the scene camera, and check that the eye tracker's microphone was switched on in its app (without it there is no sound to search). Three claps are easier to recognise in the list than one. This version does not use the pattern by itself.

### What the tab does not do
- It does not apply a shift. Comparing the sounds with the movement file of another device is a separate step that appears only when such a file exists (see *Files that wait for you*), and even then a suggested shift is saved only when you press **Use this** in the Alignment tab.
- It looks at loudness only. It does not recognise speech, voices or people, and it says nothing about who is speaking or what is said.
- It cannot read every sound track. HE-AAC sound, a recording stored in many small fragments, a sound track cut into several parts, or no sound at all gets a plain message, and the manual way (a note on the clap, key **A**, and the clock time in the saved notes) still works.

### If something goes wrong
| Message or problem | What to do |
|---|---|
| "This recording has no sound track that GazeWake can use" (or "can read") | the microphone may have been off when the walk was recorded; use the picture, or the manual way: a note on the clap |
| "... uses a kind of AAC (HE-AAC) that GazeWake cannot read", or a sentence about fragments, several parts, a changed speed or a damaged index | this sound track cannot be read; use the manual way |
| "This browser could not read the sound of this recording", or "different rate", or "cannot read sound in the background" | use a current Microsoft Edge or Chrome |
| "In part of the sound track the time stamps are uneven" | times found there may be off |
| "Stopped because you left this tab" | press the button again |
| "GazeWake did not answer while the sound was being read" | check that the black GazeWake window is still open, then press the button again |
| the tab says "This GazeWake has no clap search" | tell the person who set up GazeWake |
| "The two times are N seconds apart. A shift can be at most 3600 seconds" | check that both times belong to the same clap, the same day and the same time zone |

## Files that wait for you - three extras that show nothing until the file is there
Three parts of GazeWake work only when you put a certain kind of file next to a recording. **Without the file you see nothing of them**: no extra tab, no button, no message. All three were built on **made-up files** and have never been tried on a real one, because the pilot recordings do not have such files. Treat what they show as a first look, and tell the person who gave you GazeWake if a file is not recognised.

| You want | Put this | Where | You will see |
|---|---|---|---|
| to line up a second device's clock with the clap | a CSV file with the second device's movement (for example the raw accelerometer file of a wristband), at least 8 values a second | in the folder `signals` next to the recording's zip | in the tab *Clap*, a block "The same clap on another device" |
| to count gaze points on a surface that the eye tracker's software found | the gaze table and the fixation table of that surface (CSV) | in a folder `surfaces` next to the recording's zip | in the tab *Areas*, at the bottom, "Imported areas" |
| numbers for skin conductance or beat intervals | a CSV file with a column of skin conductance (in uS) or of beat intervals (in s or ms) | in the folder `signals` next to the recording's zip | in the tab *Statistics*, a section "Skin conductance and beat intervals" |

"Next to the zip" means in the same folder as the recording's zip file, not inside it. Do not unpack or change the zip. GazeWake only reads these files; it never changes, copies or creates anything in those folders. If a file you add does not show up, close GazeWake and start it again. A file for the `signals` folder follows the rules under *More signals from a CSV file*. Do not use the `--signals` option for these files: it gives the same file to every recording, which does not suit one person's walk.

### The same clap on another device (tab *Clap*, second half)
1. Put the second device's movement file in the folder `signals` (see the table). Its signals should be named like movement (for example `acc x`, `gyro`); otherwise GazeWake reads all of its signals.
2. Open the recording, then the tab **Clap**, and look for clap-like sounds as described under *Finding the clap*.
3. When sounds are listed and a movement file exists, a block **The same clap on another device** appears under the list. If there is more than one file, choose the one that holds the movement. Press **Look for the matching movement on the other device**. Nothing is asked of GazeWake before you press it.
4. The answer says in words how the sounds and the movements fit: **Clear**, **Unclear** or that nothing was found, with the reason, and a suggested shift, for example "If these are the same claps, the clock of the imported file "wrist" may be about 19 seconds behind the video's clock, so its data would move 19 seconds later. Suggested shift: +19.0 s." It also says how finely the method can tell times apart (it is **not** an error bar), and what is saved now for that device.
5. Press **Show this in the Alignment tab**. **Nothing is saved yet.** The Alignment tab opens with a row under that device: **Use this** saves the shift (it replaces a shift that was saved before; it is not added to it), **Dismiss** throws the suggestion away. The suggestion also disappears when the saved shifts change in the meantime.
6. After **Use this**, look at the lines. A shift is a guess until you have checked that they fit. **Reset** in the same tab takes it back.

What to expect: **Unclear is a normal answer**, also when the shift is right. Walking, talking and traffic make many sounds and many movements, and GazeWake does not call a fit "clear" when it could be a coincidence or when much else is close to it. A clear answer is mostly to be expected when the walk starts with a few claps with uneven gaps, the clapping arm wears the device, and little else happens around them. A single sound with a single movement is never called clear. The sound and the picture of a recording may be a fraction of a second apart (the tab says that this offset is not measured).

### Surface tables from the eye tracker's software (tab *Areas*, "Imported areas")
This is for walks in which the scene had printed markers and the eye tracker's own software (Neon Player's Surface Tracker, or Pupil Cloud's Marker Mapper) made a surface from them. GazeWake does not find markers or surfaces itself.
1. Put the tables of a surface in the folder `surfaces` next to the recording's zip: the **gaze table** and, if you have it, the **fixation table** of that surface (CSV files). A gaze table and a fixation table whose file names agree after the usual beginnings (`gaze_positions_on_surface_`, `fixations_on_surface_`) belong to one surface.
2. GazeWake finds out what a file is from its **first line**, not from its name. It expects these column names (capitals do not matter): for a gaze table `timestamp [ns]`, `gaze position on surface x [normalized]`, `gaze position on surface y [normalized]`, `gaze detected on surface`; for a fixation table `start timestamp [ns]`, `fixation x [normalized]`, `fixation y [normalized]`, `fixation detected on surface`. **These names were taken from the documentation and have never been checked against a real file.** If your file spells them differently, it is left out and a note names the first missing column; tell the person who gave you GazeWake what your first line says.
3. Open the recording and the tab **Areas**. At the bottom, **Imported areas** shows one row per surface for the stretch chosen in the list at the top: how long the surface was in view, how many gaze samples fell while it was in view, how many of them were on the surface, the shares, the dwell and the fixation numbers, visits. A note under it says how many rows of your tables were used.
4. Check that the tables belong to this recording: GazeWake matches their time stamps to the gaze samples of the recording to within 1 millisecond. A table of another recording matches nothing, and the note says so.

What to expect: these numbers come from your tables, not from GazeWake's own detection, and GazeWake takes the positions in them as given. They are kept apart from the areas you draw: they are not in the *Download area numbers (CSV)* file or in the Statistics tables. The words are always "gaze point on the surface", never that the person looked at something.

### Skin conductance and beat intervals (tab *Statistics*)
1. Put the CSV file in the folder `signals`. Give the columns titles that say what they are, with the unit in square brackets: for skin conductance for example `EDA [uS]`, `GSR [uS]` or `skin conductance [uS]`; for beat intervals for example `IBI [ms]` or `RR [s]`. A column called only `value`, or a unit that is missing, is not recognised as beat intervals; for skin conductance without a unit a tick box asks you to say that it is in microsiemens (GazeWake cannot check that).
2. Open the recording and the tab **Statistics**. The section **Skin conductance and beat intervals** appears when GazeWake finds such a column. If it does not appear, no column was recognised.
3. Choose the signal, choose the stretch in the list at the top of the tab, and press **Work out**.
4. For **skin conductance** you get the level in the stretch (how many values, mean, spread, quartiles, lowest, highest) and, if the signal has **2 or more values a second**, the responses: how many rises were counted, per minute, how big, how long they took and how fast they came back down. A signal with fewer values a second gets the level only, with a sentence. The two settings are a threshold (the smallest rise to count, in microsiemens; GazeWake uses a larger one when the signal is noisy) and the longest time a rise may take (in seconds); the numbers GazeWake used are shown.
5. For **beat intervals** you get SDNN, RMSSD and pNN50, which describe the variation between beats, and the mean interval. A heart rate (beats per minute, one value a second) cannot give them and is listed as a signal that cannot be used. The numbers appear only with at least 30 valid intervals, 60 seconds of them and not more than a fifth dropped; otherwise the section says why not.

What to expect: **the count of responses is a minimum.** Rises that overlap are counted as one, and a rise hidden in the tail of a bigger one is not seen. A sudden jump caused by movement can be counted as a response, and GazeWake cannot tell the two apart. A rising level may come from sweating to cool down, from movement or from the weather: the numbers describe the signal and say nothing about what the person experienced. The default settings are textbook-style starting points that nobody has checked on real data. Each signal file has its own shift in the Alignment tab; the section says which one applies.

### What these three do not do
- They do not record anything, and they send nothing anywhere.
- They do not change a recording, your notes, your areas or your time shifts. A suggested shift is saved only when you press **Use this**.
- They do not find markers or surfaces, claps or movements by themselves except as described, and they say nothing about a person.
- They have not been tried on a real file. If a real file is not recognised or the numbers look wrong, say so.

### If something goes wrong
| Message or problem | What to do |
|---|---|
| The block or section never appears | the file is not in the right folder (the one next to the zip), the column is not recognised (see the titles above), or GazeWake was not restarted after you added the file |
| "This file records about N values a second, which is too slow to show a clap" | the movement file needs at least 8 values a second; a file with one value a minute cannot show a clap |
| "Only a file that was added to GazeWake as extra signals can be searched ..." | choose an imported file in the list |
| The answer says "No sharp movement was found ..." or "None of the sounds stands out enough ..." | try another stretch of sounds in the tab *Clap*, or check that the movement file covers the time of the claps |
| "The unit of this signal is not stated as microsiemens" | tick the box if you know that it is, or add `[uS]` to the column title |
| "This signal looks like a heart rate ..." | beat intervals need one row for each beat; a heart rate in beats per minute cannot give them |
| "Responses are not looked for: this signal has fewer than 2 values per second" | the level numbers are still given |
| A note says a surface table "was left out" | read the sentence: it names the file (by a short name) and the first missing column |
| "There is nothing to show here for this recording" | there is no folder `surfaces` with a CSV file next to this recording's zip |
| "This stretch holds too many values to work out at once" | choose a shorter stretch |

## Questionnaires - questions you write yourself (tab *Survey*)
The tab **Survey** (key **M**, seventh tab) shows questions that you write yourself, lets you answer them for the recording that is open, and keeps the answers on this PC; it does not send them anywhere. A question can be answered **at a moment of the video** ("how warm is it right now?") or **after the walk** ("how much of the walk was in the shade?"). You can also bring in answers that were collected somewhere else as a spreadsheet, and download the answers, and the table of the recording with the answers added, for R, SPSS or Excel.

**Read this first.**
- The tab is built and tested on made-up questionnaires and made-up recordings only. Nobody has used it in a real study yet, and the two files it makes have not been opened in Excel, R or SPSS.
- GazeWake comes with **no ready-made questionnaire**. The example is made-up wording that you can change or delete. If you want a published questionnaire, type it in yourself and check its licence first.
- **Answers belong to the recording, not to a person.** If the same person walked twice, answer once for each walk; questions about the person (age, background) are typed again for every walk. **Please do not ask for names**, or for anything else that identifies a person: GazeWake cannot check what you write.
- GazeWake **adds up nothing**: no score, no total, no reversed items. It keeps and exports what was typed.
- Whether answers may be kept together with a recording is a question for the owner of the study and the data-protection contact (see *Your data*).

### Write a questionnaire
1. Open the tab. With no questionnaire it says "No questionnaire yet" and offers **Create the example** (it saves a made-up questionnaire that you can change) and **Write a questionnaire** (it opens the box for the text with the example in it, to start from). Later, **Edit the questions** opens the box with the text of the chosen questionnaire, and **New questionnaire** opens it for another one.
2. A questionnaire is a small text. A line that starts with `#` is a note for you and is skipped. A line like `name = "text"` is a setting (text goes in double quotes; numbers and the words `true` and `false` do not). Each question starts with the line `[[question]]`. This is the start of the example:

```
id = "walk_comfort"
title = "Comfort during and after the walk"

# A question with  when = "at"  is answered at one moment of the video.
[[question]]
id = "air_now"
text = "Right now, how warm or cool is the air around you?"
type = "scale"
when = "at"
min = -3
max = 3
min_label = "Much too cool"
max_label = "Much too warm"
```

3. At the top: `id` (the name of the questionnaire; it is also the name of its file), `title` and `intro`. For every question: `id` (its short name), `text` (the question), `type`, and `when`: `"at"` for a moment of the video (you can answer it as often as you like, each time at another moment) or `"after"` for one answer for the whole recording (the default). `help = "..."` puts a short hint under the question. `required = true` only reminds you that the question has no answer yet; nothing is ever blocked. The kinds of question:

| `type` | You also write | The answer |
|---|---|---|
| `scale` | `min` and `max` (whole numbers, for example -3 and 3), `min_label` and `max_label` (words for the two ends) | one whole number from `min` to `max`. A vote of -3 stays -3 |
| `choice` | `choices = ["first", "second", ...]` (2 to 30); `ordered = true` when they run from low to high | one of the choices. With `ordered = true` the files also get a code: 1 for the first, 2 for the second ... |
| `multi` | `choices = [...]` | one or more of the choices |
| `number` | `unit`, `low`, `high` (all optional) | a number |
| `text` | `max_chars` (up to 2000) | free text. **It is left out of the downloads** |
| `yesno` | nothing | yes or no (the files also get 1 or 0) |

4. An `id` uses small letters a to z, digits and `_`, starts with a letter and has at most 40 characters. It cannot be one of the names Windows keeps for devices (`con`, `prn`, `aux`, `nul`, `com1` to `com9`, `lpt1` to `lpt9`), it cannot end in `_code`, and `answers_in_minute` and `after_repeated` are taken. Two questions cannot have the same id. A choice cannot start with `=` or `@`.
5. **Check** reads the text and lists the problems, each with its line and column, and saves nothing. **Save questions** saves. The questionnaire is kept as a text file `surveys\<id>.toml` in GazeWake's notes folder (`%LOCALAPPDATA%\GazeWake\annotations`), exactly as you typed it, so you can also open it in Notepad. If you make or change the file in Notepad, save it as UTF-8 with the ending `.toml` (Windows may add `.txt` and hide it: a note in the tab says when it finds such a file). GazeWake reads the file again every time it is needed, so a change made in Notepad shows up the next time you open the tab.
6. **Remove this questionnaire** does not delete the file: it renames it to `<id>.toml.removed`. The answers that were given stay on this PC, and the tab shows them as "Not in the questionnaire now". If you change a questionnaire after answering, an answer that no longer fits its question is marked "No longer fits the question"; it is kept, shown and can be deleted, and it counts for nothing in the table.
7. If the file was changed outside GazeWake after you opened it, the tab says so, keeps your text in the box and offers **Load the newer file**.

### Answer the questions
1. Choose the questionnaire in **Questionnaire to answer**.
2. The questions for **after the walk** are a form. Choose or type an answer and press **Save answer**, or **Skip** when you do not want to answer; a skipped question is saved as skipped, which is not the same as a question that nobody answered. Nothing is saved by clicking, typing or the arrow keys alone: only a button saves.
3. A question for **a moment in the video** has its own button, **Answer at this moment**. Pause the video where you want to answer, then press it: a small sheet opens that shows the moment ("05:33.120 in the video, 14:05:33 on the clock") and **keeps that moment**, however long the answer takes. Answer and press **Save answer**, or **Cancel**. Press the button again at another moment for another answer.
4. Under **Saved answers** every answer is listed with its moment. **Jump to this moment** moves the playhead there (it does not select a stretch). **Edit** changes an answer, **Delete** removes it after you confirm. *Delete all answers of this questionnaire for this recording* removes all of them after you confirm; it cannot be undone.
5. The answers are saved by themselves in the file `survey_answers_<16 characters>.json` in the notes folder, next to the file of your notes, **when you save the first answer**. Before that no file exists. If the answers are changed somewhere else in the meantime (another GazeWake window, a file copied in by hand), GazeWake does not overwrite them: it loads the newer ones, says "Saved elsewhere" and asks you to make your last change again.
6. **Keys.** While the focus is inside the tab, the arrow keys, Home, End, Page Up, Page Down, Delete, the digits and the letters A, G and S belong to the form: the arrows move between the answer buttons of a scale, the digits are typed into a number box. They do not step or seek the video, make or delete a note, or switch the gaze or the sound. **M**, Escape and Tab work as before.

### Import answers from a spreadsheet
Use this when the answers were collected somewhere else and saved as a CSV file (in Excel: *Save as*, then *CSV UTF-8*). GazeWake reads the file on this PC and sends it only to GazeWake on this PC. It does not keep the file: it is sent again with each step.
1. Choose the questionnaire first (the answers go into the one that is open), then the **CSV file**.
2. Say **how the file is laid out**: one row per person with one column per question (the usual export of a survey tool), or one row per answer (a file that GazeWake saved with *Download the answers*, which it can read back).
3. For each question choose its **column**. If some questions are asked at a moment of the video, choose the **column with the time** and say how the times are written: dates and times like `2027-07-20 14:30` or `20.07.2027 14:30` (a time without a UTC offset is read in the time zone of the recording), seconds or milliseconds since 1970, or seconds from the start of the video. If the file has a column with participant names or numbers, choose it: GazeWake uses it only to pick the rows of this recording and does not keep it. If numbers are written with a decimal comma, say so, or let GazeWake find out.
4. If the clock of the device that wrote the times was off, for example by a whole hour, you can **move the times by** that many minutes or hours (at most 24 hours either way). Times in a file are only as good as that clock. A time that happens twice on the night the clocks go back, or never on the night they go forward, is refused rather than guessed: use times with a UTC offset (like `+02:00`).
5. Press **Show what would be imported**. You see the rows that are ready or have a problem, notes about rows that are left out (another participant, a time outside the recording) and the problems, each named by **row and column number** only (the sentence never repeats what was in the cell). Rows with a problem cannot be imported; the rest can. Tick the rows you want.
6. Press **Import N answers**. The answers are saved as if typed, but marked as imported, with the time as the file wrote it.
7. If you import a corrected file or the same file with another time shift, tick **Replace the earlier import**: the old answers of that import are replaced in one step, so nothing is counted twice. An answer that is in the recording already is not added twice. For a question asked once after the walk that already has an answer, tick **Replace the answers that are saved already ...** to overwrite it.
8. A file of more than about 700 KB is too big to send in one go: split it, for example one file per day, and import the parts one after the other.

### Download the answers and the table
Two buttons, in the section **Download**: **Download the answers (CSV)** and **Download the table with the answers (CSV)**. Choose the **file style** first: *Comma and decimal point* (R, SPSS and most programs) or *Semicolon and decimal comma* (Excel with German or Austrian settings; the file name gets `_excel_de`). Both are UTF-8 with the marker Excel needs. Neither has been tried in Excel yet: if one opens badly, tell the person who gave you GazeWake which one and how.
- **The answers file** has one row per answer, with the columns `survey`, `question_id`, `question`, `asked` (`at` or `after`), `type`, `start_video_s` (seconds from the start of the video, with three decimals; the milliseconds beyond that are cut off, not rounded), `time_local` (the clock time with its UTC offset), `answer`, `answer_code`, `skipped`, `source` (`viewer` or `import`) and `status`. A number is written as a number (a -3 is the number -3); text that starts with `=`, `+`, `-` or `@` gets an apostrophe in front, so that a spreadsheet does not read it as a formula. GazeWake reads this file back in the import.
- **The table with the answers** is the table that *Save table* makes (one row for each minute of the signals, with your notes) with columns added on the right. Everything that was in the table stays exactly as it was. For each question there is a column `survey_<questionnaire>_<question>`, plus a `_code` column for an ordered choice and for a yes/no question, and two more columns: `..._answers_in_minute` and `..._after_repeated`.
- **Free-text answers are left out of both files**, because text can hold a name.
- The browser puts both files in its download folder (usually `Downloads`). **They hold answers that people gave:** move them to your protected project folder and delete them from Downloads, which on many PCs is copied to the cloud.

### What the table repeats, and why
The table has one row for each minute. An answer is put into the row of the minute it belongs to, and a row starts at a whole minute, so the first row usually starts a little *before* the recording does. A made-up example: the recording starts at 07:06:25 and lasts 3.5 minutes; during it you answered a scale question "at a moment" with -3 (at the very start), 2 (at 34.9999 seconds), 1 (at exactly 35 seconds, which is 07:07:00) and 3 (at 95 seconds), and one yes/no question after the walk with "yes".

| Row | Vote | Rest (yes/no) | Answers in minute | Repeated |
|---|---|---|---|---|
| 07:04 and 07:05 (before the recording) | empty | empty | empty | empty |
| 07:06 | -0.5 | yes | 2 | 0 |
| 07:07 | 1 | yes | 1 | 1 |
| 07:08 | 3 | yes | 1 | 1 |
| 07:09 | empty | yes | 0 | 1 |
| 07:10 and 07:11 (after the recording) | empty | empty | empty | empty |

- **Answers at a moment.** A minute with two answers of a scale or a number shows their **mean** (-3 and 2 give -0.5); for any other kind of question it shows the **latest** answer of the minute. An answer exactly on a boundary (07:07:00) belongs to the **next** row. A skipped answer counts for nothing. `answers_in_minute` says how many answers are behind the numbers of that minute: 0 inside the recording means "nobody answered", empty means "this minute is not part of the recording".
- **Answers after the walk are repeated.** A person gave one answer for the whole walk. To make it easy to work with the table, GazeWake writes that one answer on **every row of the recording or the walk** (never on the minutes before or after them, which come from the database). That is a **repeated value, not a value that was measured every minute**: do not read the column as a series, and do not count the rows as if each were a separate answer. `after_repeated` is 0 on the first row that carries the answer and 1 on the rows that only repeat it. For an analysis with one number per person and walk, keep the rows with 0.

### What the tab does not do
- It adds up nothing: no score, no total, no reversed items, no comparison with a norm. It does not say what an answer means, and says nothing about the person who gave it.
- It comes with no questionnaire, and it does not check the wording or the licence of one.
- It does not link answers to a person, only to the recording. It cannot tell that two walks belong to one person.
- It has no form for building a questionnaire; you write the text.
- It has not been tried on a real questionnaire or a real survey export.

### If something goes wrong
| Message or problem | What to do |
|---|---|
| "The text needs a line like  id = "my_questionnaire"  at the top ..." | add the line with the id above the first `[[question]]` |
| A problem with "Line 12, column 1: ..." | go to that line (the button **Go to this line** helps) and read the sentence; then press **Check** again |
| "The text stops too early ..." | something is still open at the end: a quote, a bracket, or a value after an equals sign |
| "The questionnaire file was changed outside GazeWake after you opened it ..." | press **Load the newer file**, or copy your text somewhere safe first |
| "Saved elsewhere. The answers of this recording were changed somewhere else ..." | your last change was not saved: make it again |
| A note says that files in the `surveys` folder "end in .toml.txt and are not read" | save them again with the ending `.toml` only (in Notepad choose "All files" as the type) |
| "This file is not read. Its name must be the id of the questionnaire ..." | rename the file like its id, for example `comfort.toml` |
| A note says the saved survey answers "could not be read" | the damaged file was kept with the ending `.bad` in the notes folder; tell the person who maintains GazeWake |
| "The file is saved as UTF-16 ..." or "This is not a text file ..." | in Excel use *Save as* and *CSV UTF-8*; in Notepad choose the encoding UTF-8 |
| "This file was already imported into this recording ..." | tick **Replace the earlier import** |
| "Row 7, column 3: this clock time happens twice on the night the clocks go back ..." | use times with a UTC offset (like +02:00), or times counted from the start of the video |
| "... numbers like 1,234 in this column could mean 1.234 or 1234 ..." | write the numbers with a point, or say that the file uses a decimal comma |
| "This file is too big to send in one go ..." | split the file and import the parts one after the other |
| "Choose a questionnaire first." | choose one in **Questionnaire to answer** |
| The tab says "The survey part did not load; the rest works." | restart GazeWake; if it happens again, tell the person who gave you GazeWake |

## Showing stimuli on a screen - an optional part (tab *Stimulus*)
The tab **Stimulus** is **off** unless the owner of the PC switches it on. When it is on it is the eighth tab of the analysis panel (key **M**), after *Survey*. It is for studies in which a person looks at a screen: you write a small study (texts, colours, pictures, videos, each shown for a time you choose), a window of its own shows it, and GazeWake keeps a **log of what that window's screen callbacks did**. Later you can put the stimuli of a saved run on the timeline of a recording as notes. It was built and tried on made-up studies only: nobody has used it with a real screen or a real participant, and the log does **not** say when light left the screen or what a person saw.

**Switch it on.** In the folder `%LOCALAPPDATA%\GazeWake` (Windows key + R, type that, press Enter) make a text file `features.txt` that contains the word `stimulus`. Notepad may save it as `features.txt.txt`: show the file name extensions in Explorer and check. Save it as UTF-8 or Unicode. Then close GazeWake and start it again (it reads the file only when it starts). Without the file, or with the word missing, there is no tab, no page and no new file or folder. If somebody else gave you this folder, ask them before you switch it on.

**Show a study.** Open a recording (GazeWake needs one to start), press **M**, choose **Stimulus** and press **Open the presenter**. The presenter opens in its own window: best on the screen the person looks at. If your browser blocks the window, allow pop-ups for this page. In the presenter, write the study (a table of items, or *Open a study file*), choose the picture and video files with the file dialog (they stay in the browser and are never sent anywhere; the study keeps their names only), type a **label for the run (a participant code, never a name)** and press **Start the run**. The window goes full screen. **Space** or **Enter** goes on when an item waits for a key, **Escape** stops the run. At the end, check that the presenter says the log is saved; if it does not, press **Save a copy of the log**.

**The white flash.** A study can show one white flash at its start and one at its end (it is on unless you switch it off), so that the flash can be found in the scene video later. **Tell the people taking part before they sit down, and do not use it with anyone who has told you that flashing light is a problem for them.** The presenter also has a *Timing check ...*; it changes the colour of the whole window about twice a second between two close greys, and it asks you to read a warning and to tick a box first.

**Put a run on a recording.** In the tab choose the run (**Use this run**), then choose **how the run is put on the recording's time**:
- **The PC clock, assumed equal to the eye-tracker clock.** Fast, but the two clocks were not compared and may differ by a second or more. You have to tick a sentence that says so before anything is written.
- **The flash in the scene video.** Step the video to the first picture in which the whole screen is bright and press *This frame shows the start flash* (and later the same for the end flash). The mark is the middle between that picture and the one before it.

The tab shows a **preview** first: how many stimuli would be added, how many fall outside the recording (they are left out and counted), and two lists, *the parts that the data shows* and *the parts that were not measured*. GazeWake does not add them up into one number. **Nothing is written until you press *Add to timeline*.** The stimuli then appear in the **Annotations** row with their names (such as `S03 (image)`) and a note that starts with the time basis; they cannot be dragged, one **Ctrl+Z** takes the whole group away, adding the same run again replaces its notes (and any change you made to their text), and **Remove from timeline** takes away the notes of every run. At most 300 notes are added at once and at most 1,000 may be on a recording; if a run would break that, nothing is added and the tab says so. Once written, the notes are ordinary notes: they are saved with your own and appear in the files made from the saved notes.

**Two PCs.** If the stimuli are shown on one PC and the recording is looked at on another, press **Save a copy of the log** in the presenter, take the file to the other PC (keep it in your protected folder and delete the copy in Downloads) and press **Open a saved run file** in the tab there. The clock of the log is the clock of the PC that showed the stimuli.

**What the tab does not do.** It does not measure when light left the screen, and the log says nothing about what a person saw or where a person looked on the screen. It cannot start GazeWake without a recording. It has no lane of its own (the notes are in the Annotations row), it does not read the flash out of the video for you, and it sends nothing anywhere.

**Your data.** The logs are kept in a folder `stimulus` in `%LOCALAPPDATA%\GazeWake`, one small file for each run; there is no button to delete one, so remove the files by hand when you may. The log holds the label you typed, the study and the times; treat it as personal data. The downloads (`log.csv`, `signal.csv`, a saved copy of a log, a saved study) go to your Downloads folder: move them to your protected project folder and delete them from Downloads.

**If something goes wrong.**
| Message or problem | What to do |
|---|---|
| there is no tab *Stimulus* | the part is switched off, or you started GazeWake before you saved `features.txt`: check the file name and that it holds the word `stimulus`, then close GazeWake and start it again |
| the browser blocked the presenter window | allow pop-ups for this page and press the button again |
| the presenter says GazeWake does not answer | you can still run the study; press *Save a copy of the log* at the end and open that file later |
| the presenter says the log is not saved yet | press *Try saving in GazeWake again*; if it still fails, press *Save a copy of the log* before you close the window |
| the tab says the annotation row did not answer | reload the page; nothing was added |
| the tab says a run would add too many notes, or the timeline would be full | nothing was added; delete some notes, or use *Remove from timeline* first |

## Live sensors - an optional part (tab *Live*)
The tab **Live** is **off** unless the owner of the PC switches it on. When it is on, it comes after *Survey* and *Stimulus* in the analysis panel (key **M**). It shows the numbers that a sensor sends to GazeWake while it runs, as small charts, and it can keep them in files on this PC. It was built and tried on **made-up data only**: nobody has used it with a real sensor. Every source that is not made-up is marked *Unverified*, and a banner says that timing and values may be wrong. Do not rely on it for a real study before the person who gave you this folder has checked it.

**Switch it on.** In the folder `%LOCALAPPDATA%\GazeWake` make a text file `features.txt` that contains the word `live` (as for the Stimulus part above: show the file name extensions, save it as UTF-8 or Unicode, then close GazeWake and start it again). The sources are listed by the person who sets GazeWake up, in a second text file `live.json` in the same folder; GazeWake only reads it and never writes it. If that file is missing, lists nothing or has a mistake in it, the tab says so calmly and has a button *Read live.json again*. If somebody else gave you this folder, ask them before you switch it on.

**What the tab does.** One card for each source: **Start** and **Stop**, what the source is doing in words, the latest numbers and a chart. A hole in the values is a **break in the line**, never a line drawn across it. **Start recording** (with a label: **a participant code, never a name**) keeps the values of the sources that are running; **Stop recording** ends it. Under *Sessions* every recording is listed, also one that a closed window or a power cut cut off (**Rebuild the files** makes its files again from what was saved).

**What it does not do.** It sends nothing to a device and uploads nothing. It cannot start GazeWake without a recording, and a live session is not part of the recording you have open: it is kept in a folder of its own. It does not line the values up with a video by itself. To look at a session next to a recording, the person who set up GazeWake starts it again with the option `--signals` and one of the session's files (the tab lists their names), and you move the track in the **Alignment** tab by up to 3,600 seconds. Nobody has compared the clock of a sensor with the clock of the eye tracker, so the shift is found by hand.

**Your data.** The sessions are kept in a folder `live` in `%LOCALAPPDATA%\GazeWake`, one folder for each session, and treat them as personal data. The first connections that GazeWake opens, only for a source that is a device on the local network and that the owner listed, go to that device. Some kinds of source use a program library that listens on the local network by itself, and Windows may ask whether to allow it: that is the owner's decision.

## Sound numbers from a separate audio file - an optional part (tab *Voice*)
The tab **Voice** is **off** unless the owner of the PC switches it on. When it is on, it comes after *Live* in the analysis panel (key **M**; *Face* comes after it). It is only for a study in which a participant's sound was recorded **separately** from the video, as one WAV file. It works out three **estimated numbers** for every 0.2 seconds of that file: how loud the sound is, how far it rises above the background, and its pitch. It writes down **no words**, does not tell people apart, and **never reads the sound of the scene video** (the tab *Clap* does that, with its own rules). It is **experimental**: it was tried on made-up sound only, nobody has used it on a real recording, and the numbers count every sound the microphone picked up (wind, traffic, other people) and are not measurements of a person. Do not use it with a participant before the person who gave you this folder has told you how.

**Switch it on.** In the folder `%LOCALAPPDATA%\GazeWake` make a text file `features.txt` that contains the word `voice` (as for the Stimulus part above: show the file name extensions, save it as UTF-8 or Unicode, then close GazeWake and start it again). If somebody else gave you this folder, ask them before you switch it on.

**Where the audio file goes.** Make a folder called `voice` next to the recording's zip file and put **one** `.wav` file in it. Keep each recording in a folder of its own: if two recordings share a folder, GazeWake cannot tell which one the audio belongs to and reads nothing. GazeWake never creates, changes or deletes the file.

**Use it.** Open the recording, press **M** and choose **Voice**. The tab shows the file's length, sample rate and size (never its name) and a **confirmation text** from GazeWake. GazeWake **decodes none of the sound until you confirm** that text for this file. Read it, type where the agreement of the person is written down (a form or file number, **never a name**; the tab does not send or keep it), tick the box and press **Confirm**. GazeWake cannot check what you confirm: it only keeps your confirmation until GazeWake is closed, so you confirm again at the next start, and again if the file is replaced. Press **Analyse**; a bar shows how far it is and about how long is left (a long file can take many minutes), and **Stop the analysis** stops it and keeps nothing. When it is done the tab shows numbers only (how many steps have a number, and the lowest, average and highest value of each estimate). There is no sound player and no picture of the sound.

**Put the numbers on the timeline.** The audio file has its own clock, so the tab needs the **offset**: how many seconds after the start of the video the audio file starts (a minus sign if it started before). Enter your best estimate; the download stays off until you do. Press **Download the numbers (CSV)**, move the file out of your Downloads folder into the folder `signals` next to the recording's zip, and start GazeWake again. The three lines then appear next to the video, and the **Alignment** tab can move them by up to 3,600 seconds.

**What it does not do.** It gives no transcript, no name or identity of a speaker, no language and no statement about how anybody is. The recording may also hold other people's voices, and the numbers cannot tell whose sound it was. It has not been checked against a real recording, and nobody has measured how the clock of a sound recorder lines up with the video.

**Your data.** The add-on writes **nothing** to disk: the confirmation and the numbers stay in memory and are gone when you close GazeWake or press *Forget the results*. The one file that comes out is the download, which holds clock times and numbers derived from a person's sound: move it to your protected project folder and delete it from Downloads.

**If something goes wrong.**
| Message or problem | What to do |
|---|---|
| there is no tab *Voice* | the part is switched off, or you started GazeWake before you saved `features.txt`: check the file name and that it holds the word `voice`, then close GazeWake and start it again |
| "No audio file was found" | put one `.wav` file in a folder called `voice` next to the recording's zip, then press *Look at the folder again* |
| "More than one audio file was found" | keep only one `.wav` file in the folder `voice` |
| "Several recordings are stored in the same folder" | put each recording (with its folder `voice`) in a folder of its own |
| a sentence about the format of the file (not a WAV file, a compressed file with the name of a WAV file, too long, too heavy) | save the recording again as an ordinary WAV file (at most 5.5 hours; sample rate 8,000 to 192,000 per second; at most 8 channels); GazeWake reads no `m4a`, `mp3` or `mp4` |
| "The file is not the one that was confirmed" | the file was replaced or changed: read the text again and confirm again |
| the download stays off | type the offset in seconds first |

## Face-movement numbers from a separate face file - an optional part (tab *Face*)
The tab **Face** is **off** unless the owner of the PC switches it on. When it is on, it is the last tab of the analysis panel (key **M**), after *Voice*. It is only for a study in which a participant's face was recorded **separately** from the scene video. GazeWake **includes no program that looks at faces**. It can only take in **numbers that another program made** about a face recording, and it turns them into lines of **estimates of facial movement**, one number for every 0.2 seconds, that can be drawn next to the video. They are guesses made by a program from video. **They are not feelings, moods or anything about what a person is like**, and the tab never says so. It is **experimental**: it was tried on made-up numbers and a made-up program only, nobody has used it on a real face recording, and the tab says *Experimental, not validated on real recordings* all the time. Do not use it with a participant before the person who gave you this folder has told you how.

**The scene video is not an input.** GazeWake does not pick the scene video for any program, and it refuses a file in the face folder that is a byte-identical copy of it. A copy that was converted again to another size or format is not recognised, so do not put one there. A program that the owner installed can read any file you can read, the scene video included.

**Switch it on.** In the folder `%LOCALAPPDATA%\GazeWake` make a text file `features.txt` that contains the word `face` (as for the Stimulus part above: show the file name extensions, save it as UTF-8 or Unicode, then close GazeWake and start it again). If somebody else gave you this folder, ask them before you switch it on.

**What goes where.** Make a folder called `face_camera` next to the recording's zip file and put **one** file in it. Keep each recording in a folder of its own: if two recordings share a folder, GazeWake cannot tell which one the face file belongs to and reads nothing. The file is one of two kinds:
- **A table of numbers (a `.csv` file) that another program wrote**, in the style of an action-unit table of the program OpenFace. GazeWake reads only the columns whose **names** look like `AU12_r` (how strongly, on the scale of that program), `AU12_c` (present or not), a column of time (in seconds or in milliseconds), and the columns that say whether a face was found and how sure the program was. **Every other column is ignored, and a column of positions, gaze or head direction is never read or kept.** GazeWake reads the table itself and starts no program.
- **A video file of the face** (`.mp4`, `.mov` and similar) that a **program** reads. GazeWake includes no such program. If the person who set up GazeWake has installed one, it shows up in the tab with its name, its version and its licence, which the tab calls *declared by whoever set it up*: GazeWake cannot check it. GazeWake starts the program as a separate program, gives it **only** that one file, and cannot stop it from reading other files on this PC or from using the network.

**Use it.** Open the recording, press **M** and choose **Face**. The tab shows what lies in the folder (the kind, the size and the date, never a name), a **confirmation text** from GazeWake and eight cautions that cannot be folded away. GazeWake **does not analyse the face file until you confirm** the text for this file; before that it only notes the size, the date and ten small pieces of the file, to tell it from other files. Read the text, type where the agreement of the person is written down (a form or file number, **never a name**; GazeWake saves it on this PC with your confirmation), tick the boxes (for a program whose licence is not a permissive one there is one more box: that you checked the licence) and press **Confirm**. GazeWake cannot check what you confirm. Then press **Read the numbers** (or **Start the program**). A bar shows how far it is; **Stop reading** stops it and keeps nothing. When it is done the tab shows numbers only: for every line its scale and unit, how many steps have a number and how many have none, and the lowest, average and highest value. It never shows a picture or a frame of the face.

**What the confirmation is tied to, and what ends it.** The confirmation is tied to this recording and this file and, for a program, to that program. It is **saved on this PC together with the numbers**, so it is still there when you start GazeWake again, as long as the file and the program are as they were. A **replaced file**, a **changed program** (its description or one of its files) or **Withdraw the confirmation and delete the saved numbers** ends it for good: the saved numbers are deleted and the lines are taken out of GazeWake's session. GazeWake notices a swap when it next looks at the face file (when you open the tab or press a button in it), not at the moment it happens. The tab says what it compares: the size, the date and ten small pieces of the file. A change elsewhere in the file that keeps the size and the date is not seen.

**Put the lines on the timeline.** When the numbers are ready, the lines are in the list of signals on the left under **Face camera (estimated)** after the page is **loaded again** (the tab has a button that does it: *Show them now (reloads this page)*). They are **not ticked** at first; tick the ones you want to see. After you close GazeWake and start it again, press *Show saved estimates* to bring them back. A gap in a line means no usable value, never zero. The face camera has **its own clock**: GazeWake placed its start at the start of the recording, but the real difference is not known. Move the line in the **Alignment** tab (the row *Face camera (estimated)*) only if you know a moment that is visible in both.

**Where the numbers go.** The lines are kept out of the Metrics numbers, *Download segments (CSV)*, the comparison, the Statistics tables and *Save table*. The one way the numbers leave is **Download face estimates (CSV)** in the tab: a table with the estimates, the name of the program that made them and a short caution on every row, with the times of the walk. It goes to your Downloads folder, so move it to your protected project folder and delete it from Downloads.

**What it does not do.** It gives no word about what a person feels or is like, it does not tell who a person is, and it makes no picture of a face. The recording may also contain **other people's faces**, and GazeWake cannot tell whose face a program looked at. It has not been checked against people who rate faces by hand, on any recording. The names of the action units in the tab were entered from memory of the coding system and have not been checked by a person who knows it.

**Your data.** The numbers and your confirmation (with the form or file number you typed) are saved on this PC in GazeWake's own notes folder, in two small files for each recording whose names start with `face_`, and, while an installed program runs, in a scratch folder `face_tmp` there. *Delete face results and my confirmation* removes them. The time shift that you saved for the face camera in the Alignment tab stays in the shifts file of the recording (it is a number about time, not face data).

**If something goes wrong.**
| Message or problem | What to do |
|---|---|
| there is no tab *Face* | the part is switched off, or you started GazeWake before you saved `features.txt`: check the file name and that it holds the word `face`, then close GazeWake and start it again |
| "No face file was found" | put one table (`.csv`) or one face video in a folder called `face_camera` next to the recording's zip, then press *Look at the folder again* |
| "More than one file was found in the folder called face_camera" | keep only one file there |
| "This looks like the scene camera video of a recording" or "This is a zip file" | the file is a copy of a scene video or of a recording: use a separate face-camera file |
| "Several recordings are stored in the same folder" | put each recording (with its folder `face_camera`) in a folder of its own |
| "No column of action-unit numbers was found" or "no column of time" | the table does not have columns called like `AU12_r` or `AU12_c` and a time column (`timestamp` in seconds or `t_ms` in milliseconds): write the table again with those columns |
| "The file is bigger than GazeWake reads" | write the table again with only the time and the AU columns |
| "The file or the program is not the one that was confirmed" | the file was replaced or changed: read the text again and confirm again |
| "The program reported an error" followed by "The program says ..." | those words are the program's own, shown as plain text; GazeWake does not know what they mean. Nothing was kept |
| "GazeWake could not delete all the saved face data" | another program (a scanner or a backup tool) may hold the files: close it and press the delete button again |

## Compare all walks
The link *Compare all walks* (side panel) opens a page with every recording of the library: all routes on **one map**, coloured by one signal on one shared scale (or one colour per walk; from the ninth walk on a walk is grey), a table you can sort (duration, distance, speed, fixations per minute, and the mean, the highest and the hottest minute of the chosen signal; the CSV also has the blinks per minute), small plots against the minutes since the walk started, and a CSV of the table. Click a walk on the map or in the table to pick it; *Open this walk in the viewer* takes you back. The page opens up to **40** recordings, one after the other, which takes seconds for each; more are left out and the page says so. The signals are lined up only to about a minute (inferred): compare minutes, not seconds. The *hottest minute* is a number from the data and always about the air temperature of the air sensor (a walk without it shows "no data"), without the minutes while the sensor was warming up; with *One colour per walk* the signal columns show the air temperature too. Durations, distances and speeds belong to the part of the walk that lies inside the recording (the page says when a walk reaches outside it). The page keeps the recordings it opened in memory until you close GazeWake (about 80 MB for each two-hour recording): on a small PC close other programs first.

## More signals from a CSV file
You can add signals of other sensors (for example a wristband's raw data). Put the files in a folder called `signals` next to the recording's zip file (up to 20 `*.csv` files), or name them when you start: `Start_GazeWake.bat --signals "C:\folder\heart.csv"` (the option may be repeated; the file is used for every recording of the run).
- The file has a header row, one time column and columns of numbers. The time column is found by its name, in this order: `time_utc`, `timestamp_ns` (or `timestamp [ns]`), `unix_ms`, `unix_s`, `time_local` (it must carry its offset), then a plain `time` (read in the zone of `--signals-tz`, by default the `--tz` zone). `,` `;` or a tab may separate the columns. Units may be written `[unit]` or `(unit)` after the name.
- Empty cells and `nan`, `na`, `null`, `none`, `-` mean "no value". A column that is not only numbers is skipped, with a note that names the line but never repeats the text. A time that falls in the repeated or the skipped hour of a clock change is refused with the line number.
- Limits: 60 columns with numbers, 2,000 columns of any kind, 4,000,000 numbers (rows times columns with numbers), 50 MB. A larger file is refused as a whole, nothing is cut silently. With `;` or a tab as separator a number like `1,234` is ambiguous (1.234 or 1234): such a column is skipped with a note until you write the numbers with a point. A file whose times are not regular is shown as lines, not as steps, and the comparison page leaves it out (a note says so).
- Each file becomes its own source in the Alignment tab (named `imported: <file name>`; a name that looks like an identifier becomes `signals`). A movement file, or a column of skin conductance or of beat intervals, can be worked with further: see *Files that wait for you*.

## What lines up how well
The video, the gaze and the eye tracker's events share one clock: they are exact. The phone's GPS has its own clock: about one second *if the phone clock is right* (nobody has measured it). The wristband gives one value per minute (alignment about one minute, inferred). The weather station reports every 10 minutes, so a value can be up to 10 minutes old. The air sensor logs Vienna time and needs time to settle to the outside temperature (about one minute, inferred). GazeWake shows these notes under *About the alignment* in the bar along the top. Do not read second-level conclusions into minute-level signals.

## Your data
- Recordings show people's faces and exact positions. They stay on your PC. GazeWake only **reads** them; it never unpacks, copies or changes them.
- The only things GazeWake writes: your annotations, your time shifts, your areas and your survey answers (one file each per recording; a damaged copy ends `.bad`), your questionnaires (one small text file each, in a folder `surveys`), only if the optional Stimulus part is switched on the logs of its runs (one small file each, in a folder `stimulus`) and a small file that links a recording to a run, only if the optional Live part is switched on and you start a recording the files of the live sessions (a folder `live`), only if the optional Face part is switched on and you have confirmed its text two small files for each recording that start with `face_` (the numbers, and your confirmation with the form or file number you typed) and, while an installed program runs, a scratch folder `face_tmp`, a small file `gazewake.lock` that keeps a second GazeWake from starting, and `settings.json` with the folder you chose (all in `%LOCALAPPDATA%\GazeWake`). It writes nothing into the folders with your recordings. The CSV downloads are saved by your browser (see above).
- The map background is off until you switch it on; then OpenStreetMap learns which area you look at (see *The screen*).
- The colours of your areas are kept in your browser (a short code of each area and a colour name), not in the file of the areas.
- The tab *Clap* reads the sound track of a recording, which can hold other people's voices. It does not play or store the sound and writes no file; only a rough loudness summary goes to the GazeWake program on this PC, and it is not kept. Use it only on recordings that you may listen to.
- The tab *Survey* keeps your questionnaires and the answers on this PC, in GazeWake's own notes folder, and sends them nowhere. The answers are linked to the recording, not to a person; the names of the files do not reveal the recording. Do not ask for names or for anything else that identifies a person: GazeWake cannot check what you write, and the answers file holds free text as typed (the two downloads leave it out). The two downloads hold the answers people gave, and the table also the signals of the walk: move them to your protected project folder and delete them from Downloads. The browser remembers only the style of the files.
- The tab *Stimulus* (only when it is switched on) keeps the logs of its runs on this PC, in a folder `stimulus` in GazeWake's own folder, and sends them nowhere. A log holds the label you typed for the run (use a participant code, never a name), the study you showed and the times of the screen callbacks. Its downloads (`log.csv`, `signal.csv`, a saved copy of a log, a saved study) go to your Downloads folder: move them to your protected project folder and delete them from Downloads. The pictures and videos of a study stay where they are; GazeWake never copies them.
- The tab *Live* (only when it is switched on) keeps what the sources sent, when you press *Start recording*, in a folder `live` in GazeWake's own folder, and sends it nowhere. The files hold clock times and the numbers a sensor sent, and the label you typed (use a participant code, never a name). The tab downloads nothing and has no button to delete a session: close GazeWake and delete the folder of a session by hand when you may. If you copy a file somewhere, do not leave the copy in your Downloads folder.
- The tab *Voice* (only when it is switched on) reads one WAV file from a folder `voice` next to a recording's zip, only after you have confirmed a text, and writes nothing to disk: the confirmation and the numbers stay in memory until you close GazeWake. Its download (`sound_estimates.csv`) holds clock times and estimated numbers derived from a person's sound, and it goes to your Downloads folder: move it to your protected project folder and delete it from Downloads. The file may hold other people's voices; the numbers cannot tell whose sound it was. Do not type a name anywhere in the tab, and do not name the audio file after a person.
- The tab *Face* (only when it is switched on) reads one file from a folder `face_camera` next to a recording's zip, only after you have confirmed a text, and keeps the numbers made from it and your confirmation on this PC until you delete them. The lines are kept out of the Metrics numbers, the segments file, the comparison, the Statistics tables and the table that *Save table* writes. Its download (`face_estimates.csv`) holds clock times and estimated numbers derived from a person's face recording, and it goes to your Downloads folder: move it to your protected project folder and delete it from Downloads. The recording may hold other people's faces. Do not type a name anywhere in the tab, and do not name the face file after a person. A program that someone installed for the tab is a separate program that GazeWake cannot control.
- The tab *Statistics* writes no file. Its tables are downloads of your browser and describe real walks: they hold the name of each walk (participant folder and date) and clock times, unless you tick *Leave out the names of the walks and the clock times*, and the text you typed on your marks and areas either way. Move them to your protected project folder and delete them from Downloads.
- The folders `signals` and `surfaces` next to a recording's zip are only read, never changed or written to. Skin conductance, beat intervals, movement and heart rate of a person may count as data about health: keep those files in your protected data folder, do not share their numbers outside the team before the consent question is settled, and do not name the files after people. The movement match, the imported areas and the skin conductance section write no file.
- The names of extra signal files are kept in your browser (the list of ticked signals) and in the file of your time shifts. Do not name signal files after people.
- Do not copy recordings, annotation files or pictures of the video into emails, chats or repositories. Whether recordings may be shown to others depends on what the participants agreed to.

## If something goes wrong
| Message or problem | What to do |
|---|---|
| The window says GazeWake needs Python, or that the Python on this PC is too old | install Python from python.org, tick *Add python.exe to PATH*, double-click again |
| GazeWake finds no recording in the folder | choose the folder that contains the zip files (`--choose-folder`) |
| The window says the video inside an export is compressed | use the original export ("Timeseries Data + Scene Video") from the cloud; do not re-zip it |
| A recording cannot be opened | check that the file is still there and not open in another program |
| no heart rate or air temperature signals | the database was not found: start with `--db "C:\path\to\urban_heat.sqlite"` |
| The page says this GazeWake window was closed or restarted, so the page is out of date | use *Save a copy* if it is offered, then close the tab and open GazeWake again (each start has a new secret address) |
| A note says the database changes are "not saved into the file itself yet" | close the program that has the database open (a database editor) and start GazeWake again |
| A note says a database table is "a view, not a real table" | the database has to be rebuilt with the program that made it |
| A note says reading the database "took too long" | the database is damaged or very large: rebuild it, or start without it |
| A note says a table is "far larger than any recording" | download the eye-tracker export again; do not repack it |
| A note says the GPS track does not overlap the recording | check the GPS file and that its times are UTC; the route and the walk window are left out |
| A note says the start time in the recording information differs from the first video frame | nothing to do: GazeWake measured everything from the first video frame |
| "GazeWake is already running" | use the GazeWake window that is already open; if you cannot find it, close the other black window and start again |
| "... is on a network" | GazeWake does not open files on the network. Copy the recordings (or the database, the GPS file) to a drive in this PC and use that copy |
| The window says the time-zone rules of Windows cannot be read | start GazeWake with `--tz UTC` (clock times are then shown in UTC), or update Windows |
| The window says it does not know what to do with a dropped file | drag a folder with recordings or a zip file onto `Start_GazeWake.bat`, nothing else |
| port busy | another program uses the port; GazeWake tries the next ports by itself |
| A note says a signals file "could not be used" or that its times "do not overlap this recording" | check the time column, its unit and the time zone (`--signals-tz`) |
| The comparison page says a walk "cannot be opened" | the row names the reason in plain words; the other walks are not affected |
| The Alignment tab says "saved, but the page must be reloaded" | reload the page (F5); the shift is saved |

## Checking a PC
If GazeWake does not start or something seems wrong, start `Start_GazeWake.bat` with the extra word `--doctor`. A double-click cannot add a word, so use a command window: open the GazeWake folder in Explorer, click the address bar at the top, type `cmd`, press Enter, then type `Start_GazeWake.bat --doctor` and press Enter. (A shortcut to `Start_GazeWake.bat` with ` --doctor` after the file name in its *Target* box does the same.) It checks Python, Windows, the time-zone rules, the browser, the network port, your notes folder, the data folder and the database, and says for every line **OK**, **LOOK** or **PROBLEM** and what to do. The report shows only counts, never the names of recordings, people or folders, so you can send it to the person who maintains GazeWake. `--version` shows the version.

## What GazeWake does not do
It includes no program that analyses faces, and the scene video is not an input to the Face part (a byte-identical copy of it is refused; a converted copy is not recognised). It writes down no words and tells no people apart: there is no transcript, no recognition of a speaker, and no statement about how anybody feels. It takes in the numbers of sensors while it runs only through an optional part, switched off unless the owner of the PC switches it on (tab *Live*); nothing is uploaded, and the first connections it opens go only to devices that the owner configured on the local network. That part was tried on made-up data only, and no real sensor has been used with it. An optional part, switched off unless the owner of the PC switches it on (tab *Stimulus*), can show texts, colours, pictures and videos in a window of its own and log what the page's screen callbacks did; it does not measure when light left the screen. Another optional part, switched off unless the owner of the PC switches it on (tab *Voice*), can, after the person at the PC has confirmed a text that GazeWake cannot check, work out three estimated numbers (the sound level, how far the sound is above the background, and the pitch) from **one separately supplied participant WAV file**; it never reads the sound of the scene video, it uploads nothing, it was tried on made-up sound only, and no real recording has been analysed. A further optional part, switched off unless the owner of the PC switches it on (tab *Face*), can, after the person at the PC has confirmed a text that GazeWake cannot check, turn **one separately supplied face-camera file** into numbers that estimate facial movement (nothing about how anybody feels): either a table of numbers that another program wrote, or the output of a program that the owner installed and that GazeWake starts as a separate program (GazeWake includes none, and cannot stop it from reading other files or from using the network); it was tried on made-up data only, and no real face recording and no real program have been used. GazeWake can show questions that you write yourself and keeps the answers on this PC; it does not send them anywhere. It adds up no scores, and it comes with no questionnaire except a made-up example. (The tab *Clap* looks for short, sharp sounds by their loudness only; it does not recognise speech, voices or people, and it applies no time shift by itself.) Its statistics are limited: it describes a walk, compares walks with intervals and effect sizes (no p-values for now) and exports tables for R, SPSS and Excel; it runs no other tests, and its numbers have not been checked against another program or on real recordings. It does not find objects by itself: areas of interest are outlined and moved by hand (tab *Areas*), and their numbers rest on a gaze-to-picture match that has not yet been checked on real recordings. Three further parts (a second device's movement file for the clap search, surface tables from the eye tracker's software, skin conductance and beat intervals) wait for files that nobody has shown yet and show nothing until the files are put next to a recording; they were built on made-up files only. It is a viewer and a note-taking tool for recordings you already have.
