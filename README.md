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