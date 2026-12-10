# Status and limits

What was checked, what was not, and what GazeWake does not do. The [README](../README.md) gives the short version.

## Status of each feature

Everything was built and tested on made-up data and is not validated on real recordings. "Made-up data" means data written by the tests (generated tables, generated or byte-built video and sound, simulated streams, a fake program), with expectations worked out by hand or by an independent second implementation. No row below has been confirmed on a real recording: nobody has checked on a real recording that the gaze marks sit on the right things, and the numbers were not compared with the manufacturer's cloud software or with commercial analysis platforms. Do not rely on a number from GazeWake for a decision or a publication without checking it yourself.

Real eye-tracker exports were used only to read the file layout, the timing and a few aggregate counts (for example how large a share of the gaze rows carries a blink id), never their content. The documents quote those few aggregate numbers; no real recording, no picture from one and no data row of one is in this repository.

| Feature | Built and tested on | Still needs |
|---|---|---|
| Viewer: video from the zip, gaze point, map, signal lines, lanes, notes, CSV files | Made-up exports and a short generated video; Python tests and a browser run in Edge | A person to check on a real recording that the gaze marks sit on the right things; the real clocks of the devices have not been measured |
| Metrics, gaze heat map, route numbers | Made-up recordings; hand-computed expectations | A comparison with the manufacturer's cloud software or another trusted tool |
| Alignment (hand-made time shifts) | Made-up recordings | Real devices and a real event seen by two devices |
| Areas of interest | Made-up recordings and shapes | The same check of the gaze marks on a real recording; counts may be off by some distance until then |
| Clap tab (loud, sharp sounds in the video's sound track) | Made-up MP4 files and made-up loudness curves | A real recording with a real clap, listened to by a person |
| Statistics and export | Made-up walks; the tables have not been opened in Excel, and the R script and SPSS syntax have not been run in R or SPSS. No p-value is shown, on purpose | A person to open the files in the programs and say if they work |
| Survey tab | Made-up questionnaires and recordings | A real questionnaire, tried by a person; the files have not been opened in Excel, R or SPSS |
| Compare all walks | Made-up walks | Real walks |
| Parts that wait for files (movement file, surface tables, skin conductance and beat files) | Made-up files | A real file of each kind |
| Stimulus (optional) | Made-up studies; the page's callbacks, not the light of a real screen | A real screen measured with a light sensor; a person to try it |
| Live (optional) | Simulated streams and loopback sockets; every real source is marked *Unverified* | A real device |
| Voice (optional) | Made-up sound only | A real, agreed voice recording and a person to judge the numbers |
| Face (optional) | Made-up tables and a fake program | A real face recording, a real program of the owner's choice, and a written approval from the data-protection side of your study |
| Windows app (installer with its own Python) | The build tooling and its offline tests on made-up files (the file selection and the refusals, the pins, the installer script, the signature check on canned answers). On the development PC only, with a made-up recording (Smart App Control was on there and refused the final file earlier; it was switched off for the last test). The final `Setup.exe` of release 0.14.0 as published (14 MB, 1117 files, downloaded with the GitHub command-line tool, its SHA-256 equal to the published one; the signature of every program file was checked when it was built) was installed silently, with Smart App Control off, into a folder with a space and an accented letter, started the way its shortcut starts it (its window was found, it listened on `127.0.0.1` only, closing the window stopped it with exit code 0 and gave the notes lock back) and uninstalled (program folder, shortcuts and uninstall entry gone, the notes folder kept): 49 checks of `tools/verify_windows_app.py`, none failed, and nothing was left behind. With Smart App Control on, that PC had refused this file earlier on its one try (new and unsigned; the build before it, which differed only in the text of one document, was refused in ten tries over about an hour). The files that it unpacked were equal to the list of 1117 files, and an address without the secret was refused. The viewer was seen once in an Edge app window without tabs and address bar, in an earlier test; the 49 checks start the app with `--no-browser` and did not look at that window | Not tried: a second PC, a PC with no Python at all, a copy downloaded with a browser (it carries the mark that makes Windows SmartScreen ask first), the wizard clicked by hand, or a PC with Smart App Control on (the build PC refused the file with it on); the installer is not signed, so Windows may warn or Smart App Control may refuse it; in the Edge app window the presenter window, full screen and downloads were not tried; the zip route stays the fallback |
| Windows 11 and Edge | One development PC | Other PCs |

## What GazeWake does not do

- It uploads nothing and changes, copies and unpacks no recording. This sentence, and this page, are about the browser viewer. The desktop app `gazewake_qt`, which is in the repository only, is different: for example, it copies the files that a person adds into a study folder (`docs/DATA_POLICY.md`).
- It includes no program that analyses faces. The scene video is not an input to the Face part: a byte-identical copy of it is refused, but a re-encoded copy is not recognised, and a program that the owner installs for the Face part is handed a face-camera video file and can read any file the user can read. It writes down no words and tells no people apart (no transcript, no speaker recognition) and makes no statement about how anybody feels.
- It is not a replacement for a commercial platform or for the manufacturer's own software, and it does not claim the same numbers.
- It runs on Windows 11 only. Nothing is done for macOS or Linux. The Windows installer is not signed with a certificate (see `docs/WINDOWS_APP.md`).
