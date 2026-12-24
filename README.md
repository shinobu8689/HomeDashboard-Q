Dashboard for home server

features:
Big Clock
Minimal Clock
Weather Card
RSS Feed Card
System Usage Card
URL Card
Clock Card
Media (Image/Video) Card
Book Card
Calendar Card
Time Announcement wvia VoiceVox Engine
Local Network file transfer
Media Player Card


Note to start the server

uvicorn rss_proxy:app --host 0.0.0.0 --port 8787

Open output A at http://127.0.0.1:8787/ and output B at
http://127.0.0.1:8787/stage in the same browser profile. While idle, B shows only the
clock, with its date and weather matching A. In Settings > Stage, choose whether
playback on B shows album-shelf YouTube videos or a full-screen Now Playing widget.
Audio uses B's player when available, otherwise it stays on the main dashboard.

Select Settings > General > Dashboard mode > Half & Half to show the 3x3 dashboard
and Stage together. Landscape displays the dashboard on the left and Stage on the
right; portrait displays the dashboard on top and Stage on the bottom. Half & Half
retains the dashboard clock bar and edge margins, and keeps its 3x3 card layout
separate from the other dashboard modes.


todo:
half and half messes up the audio source