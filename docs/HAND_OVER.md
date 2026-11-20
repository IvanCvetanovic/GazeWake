# GazeWake - a guide for the first people who try it

This is a **preview**. GazeWake was built and tested on made-up data only. The structure of real eye-tracker exports was looked at, but no number has been validated on real recordings or compared with the numbers of another program, and how it behaves on your PC is not yet known. If something does not work or looks wrong, please tell the person who gave you this folder.

## What it is
GazeWake replays a walk you recorded already: the eye tracker's video with a circle where the person looked, a map of the route, and lines for heart rate, air temperature and more, on one time line. It uploads **nothing**, and everything stays on this PC. Only an optional part for live sensors, switched off unless the person who gave you this folder switches it on, opens connections of its own, and the first of them go only to devices that were configured on the local network. (An optional Face part can start a program that the person who gave you this folder installed; GazeWake cannot stop such a program from reading other files or using the network.)

## What you need
- Windows 11.
- Microsoft Edge or Google Chrome.
- Python 3.11 or newer from python.org (tick "Add python.exe to PATH" in the installer).
- The recordings as they come from the eye tracker's cloud: one zip file each. Do not unpack them.

Heart rate, air temperature and the map need the study database (a file called `urban_heat.sqlite`) or a GPS file. Without them you still get video, gaze and eye-movement lanes.

## Start
1. Right-click the zip, click **Extract All**, change the folder to `C:\` and click **Extract**. If Windows refuses, use a short folder on the Desktop. You get a folder called GazeWake.
2. In that folder (not inside the zip) double-click **Start_GazeWake.bat**. A black window opens. Leave it open. Closing it stops GazeWake.
3. The first time, choose the folder with your recording zips. GazeWake remembers it.
4. Your browser opens. If you see a list, click one recording.

Windows may warn about a file from e-mail or download. Click **Run**, or **More info** and **Run anyway**. To avoid it, right-click the zip first, open **Properties**, tick **Unblock**, click OK.

## The first five minutes
- **Space** plays and pauses. A click on the video does the same.
- **Click the route** on the map. The video jumps there.
- **Arrow keys**: left and right move one picture, up and down change the speed.
- **M** opens the analysis tools: numbers for a stretch, a heat map of the gaze, and the tab **Areas**, where you outline a part of the picture (a shop window, a sign) and get the count of gaze points inside it. The gaze circle has not yet been checked by eye against real recordings, so those numbers may be off by some distance. **M** again closes them.
- **A** puts a note at this moment. Double-click the note to name it.
- **Compare all walks** (left side, under "Analysis") shows every walk on one map.
- **S**, or the button **Sound**, turns the sound on and off. It is off at the start. It can hold other people's voices: use headphones.
- **M**, tab **Clap**: looks through the sound track for short, sharp sounds that might be a hand clap, to help line up another device's clock. When you press its button GazeWake reads the sound track but does not play or store it. You check each sound by ear (key **S**) and type any time shift into the Alignment tab yourself. Tried on made-up recordings only. Use it only on recordings you may listen to.
- **M**, tab **Statistics**: how the values of a walk are spread, a careful comparison of walks (two groups, or pairs), and tables for R, SPSS and Excel. It shows no p-value on purpose: with a handful of walks the smallest possible p-value is large. Tried on made-up recordings only; the tables have not been opened in Excel, R or SPSS yet, so please say if one does not open.
- **M**, tab **Survey**: questions that you write yourself as a small text file (the tab offers a made-up example), answered for the open recording at a moment of the video or after the walk, or imported from a spreadsheet, and downloaded as two tables for R, SPSS and Excel. The answers stay on this PC and belong to the recording, not to a person: please do not ask for names. It adds up no scores. Tried on made-up recordings only; the tables have not been opened in Excel yet, so please say if one does not open.
- **Stimulus (only if the person who gave you this folder switched it on).** If your analysis panel has no tab called **Stimulus**, ignore this. It can show texts, colours, pictures and videos in a window of its own and keep a log of what that window's screen did (it does not know when light left the screen); a saved run can be added to the timeline as notes, but only when you press its button. The logs are kept on this PC in `%LOCALAPPDATA%\GazeWake\stimulus`; type a participant code, never a name, as the label of a run. A study can show a white flash at the start and the end: tell the people taking part first, and leave it out for anyone who has said that flashing light is a problem. Tried on made-up studies only; please do not use it with a participant before the person who gave you this folder has told you how.
- **Live sensors (only if the person who gave you this folder switched it on).** If your analysis panel has no tab called **Live**, ignore this. It shows the numbers that a sensor sends while GazeWake runs, and it can keep them in files on this PC, in the folder `live` in `%LOCALAPPDATA%\GazeWake`. It was tried on made-up data only: every real source is marked *Unverified*, and a banner says that timing and values may be wrong. Type a participant code, never a name, as the label of a recording, and please do not use it with a participant before the person who gave you this folder has told you how.
- **Sound numbers from a separate audio file (only if the person who gave you this folder switched it on).** If your analysis panel has no tab called **Voice**, ignore this. It works out three estimated numbers (how loud, how far the sound is above the background, and the pitch) from one WAV file that was put in a folder `voice` next to the recording's zip, and only after you have confirmed a text that GazeWake cannot check. It writes down no words, tells nobody apart and never reads the sound of the video, and it keeps nothing on disk; its download goes to your Downloads folder, so move it to your project folder and delete it there. It was tried on made-up sound only: please do not use it with a participant before the person who gave you this folder has told you how.
- **Face-movement numbers from a separate face file (only if the person who gave you this folder switched it on).** If your analysis panel has no tab called **Face**, ignore this. It turns numbers that another program made about a separate face recording into lines that **estimate facial movement** (not feelings), after you have confirmed a text that GazeWake cannot check. GazeWake includes no face-analysis program. The video of the eye tracker is not an input to it (a byte-identical copy is refused, a converted copy is not recognised), and a program that the owner installed can read any file you can read. The numbers and your confirmation are saved on this PC; the file it can download goes to your Downloads folder, so move it to your project folder and delete it there. It was tried on made-up data only: please do not use it with a participant before the person who gave you this folder has told you how.
- **Files that wait for you.** Three extras (a second device's movement file next to the Clap tab, surface tables from the eye tracker's software in the Areas tab, skin conductance and beat files in the Statistics tab) show nothing until such a file is put next to a recording. They were built on made-up files and have never seen a real one, so you can ignore them for now; the user guide, section "Files that wait for you", says what goes where.

## Where things are saved
- Notes, time shifts, areas and survey answers (and your questionnaires, in a folder `surveys`) are saved by themselves in `%LOCALAPPDATA%\GazeWake\annotations`; if the optional Face part is on, so are its numbers and your confirmation (files that start with `face_`). To open it: Windows key + R, type `%LOCALAPPDATA%\GazeWake`, Enter.
- **Save notes**, **Save table**, the Areas tab's **Download area numbers (CSV)**, the Statistics tab's tables, the Survey tab's two files, the Voice tab's numbers file and the Face tab's numbers file put files in your Downloads folder. They hold real times, heart rates and gaze counts: move them to your project folder and delete them from Downloads.

## If something does not work
1. Open the GazeWake folder in Explorer. Click the address bar at the top, type `cmd` and press Enter.
2. Type `Start_GazeWake.bat --doctor` and press Enter.
3. Every line says OK, LOOK or PROBLEM and what to do. Send the report to the person who gave you this folder. It holds no names of people, recordings or folders.

## Privacy
Recordings show faces and exact places. GazeWake never changes or copies them. Keep recordings, notes and pictures of the video out of e-mails and chats, and take no screenshots of the video. Others may see a recording only if the participants agreed. The map background is off until you switch it on (your browser then remembers the choice); then OpenStreetMap learns which area you look at.

## Who to ask
The person who gave you this folder. The maker tried GazeWake on one PC only (Windows 11, Edge). This page has not been tried with a new user yet: if a step does not work as written, please say so.
