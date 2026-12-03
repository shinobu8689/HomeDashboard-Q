"""Read album.txt (one YouTube Music link per line) for the dashboard's Album shelf panel.

A line is either an album / playlist link (music.youtube.com/playlist?list=OLAK5uy...) or a single song
(music.youtube.com/watch?v=<video id>, or youtu.be/<video id>). A single shows up as a one-track "album"
with "type": "single" (the cover and year come from the release the song belongs to, when it has one).

scan_album_shelf(path) -> {
    "title": str,
    "albums": [{"id": str, "name": str, "artist": str, "year": str, "cover": str, "url": str,
                "type": "album" | "single",
                "tracks": [{"number": int, "name": str, "url": str, "duration": str}]}],
    "warnings": [str],
}
`cover` is an https image URL (the dashboard loads it straight from Google's image servers).
`url` of a track opens that song on YouTube Music; nothing is downloaded or stored locally.

lookup_song_cover(title, artist, duration) -> {"found": bool, "cover": str, "album": str, "title": str, "artist": str}
    is for the Now Playing card: it finds the song that is playing on YouTube Music and returns its album cover.

Needs:  pip install ytmusicapi   (no login required for public albums)

A relative `path` is resolved against the folder this file lives in. Blank lines and lines starting
with '#' are ignored. Titles come back in TITLE_LANGUAGE (Japanese by default). Album details are cached
in album_cache.json next to this file, so only new lines are looked up online; delete that file (or lower
CACHE_TTL) to force a refresh.
"""
import json
import re
import time
import unicodedata
from pathlib import Path
from urllib.parse import parse_qs, urlparse

BASE_DIR = Path(__file__).resolve().parent
# Language YouTube Music is asked to answer in. "ja" gives the Japanese (original) album and song titles;
# use "en" for English / romanised ones. Cached albums are kept per language, so changing this just refetches.
TITLE_LANGUAGE = "ja"
CACHE_PATH = BASE_DIR / "album_cache.json"
CACHE_TTL = 30 * 24 * 3600  # seconds a cached album is trusted
TRACK_URL = "https://music.youtube.com/watch?v={video}"
URL_RE = re.compile(r"https?://\S+")
ALBUM_PLAYLIST_PREFIX = "OLAK5uy"  # YouTube Music's id for an album's audio playlist
BROWSE_ID_RE = re.compile(r"^MPREb_[\w-]+$")
VIDEO_ID_RE = re.compile(r"^[\w-]{11}$")
RADIO_PREFIXES = ("RD", "LM")  # auto-generated "mix" / "liked music" lists: a link carrying one is just its song


def parse_album_url(url):
    """Return ('browse', MPREb_...), ('playlist', list_id) or ('song', video_id) for a YouTube / YouTube Music link, else None."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if not (host == "youtu.be" or host.endswith("youtube.com")):
        return None
    match = re.search(r"/browse/([\w-]+)", parsed.path)
    if match and BROWSE_ID_RE.match(match.group(1)):
        return "browse", match.group(1)
    video = (parse_qs(parsed.query).get("v") or [""])[0]
    if host == "youtu.be":
        video = parsed.path.strip("/").split("/")[0]
    if not VIDEO_ID_RE.match(video):
        video = ""
    list_id = (parse_qs(parsed.query).get("list") or [""])[0]
    if list_id and not (video and list_id.startswith(RADIO_PREFIXES)):
        return "playlist", list_id
    if video:
        return "song", video
    return None


def read_album_lines(path):
    """The URLs in album.txt, in order, without blanks, comments or duplicates."""
    file = Path(path).expanduser()
    if not file.is_absolute():
        file = BASE_DIR / file
    if not file.is_file():
        raise FileNotFoundError(f"Not a file: {file}")
    urls, seen = [], set()
    for raw in file.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        found = URL_RE.search(line)
        if found and found.group(0) not in seen:
            seen.add(found.group(0))
            urls.append(found.group(0))
    return urls


def _best_cover(thumbnails):
    """Largest thumbnail, asked for at 600 px square when it is one of Google's resizable image URLs."""
    if not thumbnails:
        return ""
    best = max(thumbnails, key=lambda t: (t.get("width") or 0) * (t.get("height") or 0))
    url = best.get("url") or ""
    return re.sub(r"=w\d+-h\d+.*$", "=w600-h600-l90-rj", url)


def _artist_names(artists):
    return ", ".join(a.get("name", "") for a in (artists or []) if a.get("name"))


def _build_album(source_url, data, playlist_id, warnings):
    tracks = []
    for entry in data.get("tracks") or []:
        video = entry.get("videoId")
        if not video:
            warnings.append(f"'{data.get('title', source_url)}': skipped an unavailable track '{entry.get('title', '?')}'")
            continue
        url = TRACK_URL.format(video=video)
        if playlist_id:
            url += f"&list={playlist_id}"
        tracks.append({
            "number": len(tracks) + 1,
            "name": entry.get("title") or "",
            "url": url,
            "duration": entry.get("duration") or entry.get("length") or "",
        })
    artists = data.get("artists") or ([data["author"]] if data.get("author") else [])
    return {
        "id": playlist_id or source_url,
        "name": data.get("title") or source_url,
        "artist": _artist_names(artists),
        "type": "album",
        "year": str(data.get("year") or ""),
        "cover": _best_cover(data.get("thumbnails")),
        "url": f"https://music.youtube.com/playlist?list={playlist_id}" if playlist_id else source_url,
        "tracks": tracks,
    }


def _album_from_album_page(client, url, playlist_id, warnings):
    """The normal route: playlist id -> album id -> full album details (cover, year, track list)."""
    browse_id = client.get_album_browse_id(playlist_id)
    if not browse_id:
        raise LookupError("no album id was found for this playlist")
    return _build_album(url, client.get_album(browse_id), playlist_id, warnings)


def _album_from_play_queue(client, url, playlist_id, warnings):
    """What YouTube Music queues when the album is played: works when the album page cannot be read."""
    tracks = client.get_watch_playlist(playlistId=playlist_id, limit=200).get("tracks") or []
    if not tracks:
        raise LookupError("the play queue is empty")
    first = tracks[0]
    names = []
    for entry in tracks:
        for artist in entry.get("artists") or []:
            if artist.get("name") and artist["name"] not in names:
                names.append(artist["name"])
    data = {
        "title": (first.get("album") or {}).get("name") or first.get("title") or "",
        "artists": [{"name": name} for name in names[:4]],
        "thumbnails": first.get("thumbnail") or first.get("thumbnails"),
        "tracks": tracks,
    }
    return _build_album(url, data, playlist_id, warnings)


def _album_from_playlist(client, url, playlist_id, warnings):
    return _build_album(url, client.get_playlist(playlist_id, limit=None), playlist_id, warnings)


def _album_from_browse_id(client, url, browse_id, warnings):
    data = client.get_album(browse_id)
    return _build_album(url, data, data.get("audioPlaylistId"), warnings)


def _build_single(url, video_id, song, cover, year):
    return {
        "id": video_id,
        "name": song.get("title") or url,
        "artist": _artist_names(song.get("artists")),
        "type": "single",
        "year": str(year or ""),
        "cover": cover,
        "url": TRACK_URL.format(video=video_id),
        "tracks": [{
            "number": 1,
            "name": song.get("title") or "",
            "url": TRACK_URL.format(video=video_id),
            "duration": song.get("length") or song.get("duration") or "",
        }],
    }


def _single_from_song(client, url, video_id, warnings):
    """A single song: its details from the play queue, its square cover and year from the release it belongs to."""
    tracks = client.get_watch_playlist(videoId=video_id, limit=1).get("tracks") or []
    if not tracks:
        raise LookupError("YouTube Music returned nothing for this song")
    song = tracks[0]
    cover, year = "", song.get("year") or ""
    release = (song.get("album") or {}).get("id")
    if release:
        try:  # the release page has the square cover (a music video's own picture is 16:9)
            page = client.get_album(release)
            cover = _best_cover(page.get("thumbnails"))
            year = page.get("year") or year
        except Exception as error:
            warnings.append(f"{url}: could not read the release page ({type(error).__name__}: {error}); using the song's picture")
    cover = cover or _best_cover(song.get("thumbnail") or song.get("thumbnails"))
    return _build_single(url, video_id, song, cover, year)


def _single_from_song_details(client, url, video_id, warnings):
    """Fallback: the song's own page (title, artist and picture only)."""
    details = client.get_song(video_id).get("videoDetails") or {}
    if not details.get("title"):
        raise LookupError("no song details were found")
    song = {
        "title": details.get("title"),
        "artists": [{"name": details["author"]}] if details.get("author") else [],
        "length": "",
    }
    seconds = int(details.get("lengthSeconds") or 0)
    if seconds:
        song["length"] = f"{seconds // 60}:{seconds % 60:02d}"
    cover = _best_cover((details.get("thumbnail") or {}).get("thumbnails"))
    return _build_single(url, video_id, song, cover, "")


def _attempts(client, url, warnings):
    """The ways to look a link up, best first, as (name, function) pairs."""
    parsed = parse_album_url(url)
    if parsed is None:
        raise ValueError("not a YouTube Music album, playlist or song link")
    kind, identifier = parsed
    if kind == "song":
        return [
            ("song", lambda: _single_from_song(client, url, identifier, warnings)),
            ("song details", lambda: _single_from_song_details(client, url, identifier, warnings)),
        ]
    if kind == "browse":
        return [("album", lambda: _album_from_browse_id(client, url, identifier, warnings))]
    steps = []
    if identifier.startswith(ALBUM_PLAYLIST_PREFIX):
        steps.append(("album page", lambda: _album_from_album_page(client, url, identifier, warnings)))
        steps.append(("play queue", lambda: _album_from_play_queue(client, url, identifier, warnings)))
    steps.append(("playlist", lambda: _album_from_playlist(client, url, identifier, warnings)))
    return steps


def fetch_album(client, url, warnings):
    """Look one link up on YouTube Music, trying each route until one returns tracks.

    Raises ValueError for links that are not albums/playlists, and RuntimeError (saying what each route
    failed with) when none worked.
    """
    failures = []
    for name, attempt in _attempts(client, url, warnings):
        try:
            album = attempt()
        except Exception as error:
            failures.append(f"{name}: {type(error).__name__}: {error}")
            continue
        if album["tracks"]:
            if failures:
                warnings.append(f"'{album['name']}' came from the {name} route after: " + "; ".join(failures))
            return album
        failures.append(f"{name}: no tracks returned")
    raise RuntimeError("; ".join(failures))


def _load_cache():
    try:
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_cache(cache):
    try:
        CACHE_PATH.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass  # a read-only folder just means no caching


def scan_album_shelf(path, client=None, language=None):
    """`client` is only for tests; normally a ytmusicapi.YTMusic() is created on the first lookup."""
    language = language or TITLE_LANGUAGE
    urls = read_album_lines(path)
    cache = _load_cache()
    albums, warnings, now = [], [], time.time()
    changed = False
    own_clients = client is None   # real lookups may fall back to an English client; a test client is used as given
    english = None
    for url in urls:
        key = f"{language}|{url}"
        cached = cache.get(key)
        if cached and now - cached.get("fetched", 0) < cached.get("ttl", CACHE_TTL):
            albums.append(cached["album"])
            continue
        if parse_album_url(url) is None:
            warnings.append(f"Ignored {url}: not a YouTube Music album, playlist or song link")
            continue
        album, failure, ttl = None, None, CACHE_TTL
        try:
            if client is None:
                from ytmusicapi import YTMusic  # imported late so a missing package is a clear message
                client = YTMusic(language=language)
            album = fetch_album(client, url, warnings)
        except ImportError:
            raise RuntimeError("ytmusicapi is not installed: run  pip install ytmusicapi")
        except Exception as error:  # one bad line should not hide the other albums
            failure = error
        if album is None and own_clients and language != "en":
            try:  # some albums only parse in English: better English titles than no album
                if english is None:
                    from ytmusicapi import YTMusic
                    english = YTMusic(language="en")
                album = fetch_album(english, url, warnings)
                warnings.append(f"{url}: '{language}' titles failed ({failure}); loaded in English instead")
                ttl = 24 * 3600  # asked again after a day, in case the preferred language works by then
            except Exception as error:
                failure = f"{failure}; English retry: {error}"
        if album is None:
            if cached:
                albums.append(cached["album"])
                warnings.append(f"Could not refresh {url} ({failure}); showing the saved copy")
            else:
                warnings.append(f"Could not load {url}: {failure}")
            continue
        cache[key] = {"fetched": now, "ttl": ttl, "album": album}
        albums.append(album)
        changed = True
    if changed:
        _save_cache(cache)
    return {"title": Path(path).stem, "albums": albums, "warnings": warnings}


def diagnose(url, client=None, language=None):
    """Try every route for one link and print what each did. Run:  python album_shelf.py <url or album.txt>"""
    import traceback
    language = language or TITLE_LANGUAGE
    if client is None:
        import ytmusicapi
        print(f"ytmusicapi {getattr(ytmusicapi, '__version__', '?')}, language '{language}'")
        client = ytmusicapi.YTMusic(language=language)
    print(url)
    try:
        steps = _attempts(client, url, [])
    except ValueError as error:
        print(f"  {error}")
        return
    for name, attempt in steps:
        try:
            album = attempt()
        except Exception:
            print(f"  {name}: FAILED\n" + "".join("    " + line for line in traceback.format_exc(limit=-3).splitlines(True)))
            continue
        first = album["tracks"][0] if album["tracks"] else {}
        print(f"  {name}: ok - '{album['name']}' by {album['artist'] or '?'}, {len(album['tracks'])} tracks, "
              f"cover {'yes' if album['cover'] else 'NO'}, first track '{first.get('name', '-')}' {first.get('duration', '')}")


if __name__ == "__main__":
    import sys
    targets = sys.argv[1:] or ["album.txt"]
    for target in targets:
        for link in ([target] if target.startswith("http") else read_album_lines(target)):
            diagnose(link)


# ----- Now Playing cover -----
MIN_COVER_SCORE = 5            # a match needs the title plus the artist or the length to agree
NEGATIVE_TTL = 24 * 3600       # a song that was not found is looked up again after a day


def _norm(text):
    """Case, width and punctuation insensitive form, so 'Lullaby!' matches 'lullaby' and ＡＢＣ matches abc."""
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text or "").casefold())


# "【MV】", "(Official Video)", "- Music Video" and similar tags that a music video's title carries
_DECORATION = re.compile(
    r"[【\[\(（]\s*(?:official\s*)?(?:music\s*video|video|mv|m/v|lyric\s*video|lyrics?|audio|visuali[sz]er)\s*[】\]\)）]"
    r"|\s[-–—|/]\s*(?:official\s*)?(?:music\s*video|video|mv|lyric\s*video)\s*$",
    re.IGNORECASE)


def _title_variants(title):
    """The title as given, then without MV-style tags (when that changes anything)."""
    cleaned = re.sub(r"\s+", " ", _DECORATION.sub(" ", title)).strip(" -–—|/")
    return [title] + ([cleaned] if cleaned and cleaned != title else [])


def _score_song(result, title, artist, duration):
    wanted_title, found_title = _norm(title), _norm(result.get("title"))
    if not found_title or not wanted_title:
        return 0
    if found_title == wanted_title:
        score = 4
    elif found_title in wanted_title or wanted_title in found_title:
        score = 2
    else:
        return 0  # the title has to at least overlap
    wanted_artist = _norm(artist)
    names = [_norm(a.get("name")) for a in (result.get("artists") or [])]
    if wanted_artist and any(n and (n in wanted_artist or wanted_artist in n) for n in names):
        score += 3
    seconds = result.get("duration_seconds")
    if duration and seconds:
        gap = abs(seconds - duration)
        score += 2 if gap <= 3 else 1 if gap <= 8 else 0
    return score


# Languages YouTube Music is asked to search in for a playing song's cover, in order. English comes first because
# searching with TITLE_LANGUAGE ("ja") could miss titles; Japanese is the second chance. Albums still use TITLE_LANGUAGE.
COVER_LANGUAGES = ("en", "ja")
_search_clients = {}   # one ytmusicapi client per language, made on first use and kept


def _search_client(language):
    if language not in _search_clients:
        from ytmusicapi import YTMusic
        _search_clients[language] = YTMusic(language=language)
    return _search_clients[language]


def lookup_song_cover(title, artist="", duration=None, client=None, language=None):
    """Find the playing song on YouTube Music and return its album cover (600 px square where possible).

    `duration` is the song's length in seconds, if known; it helps pick the right version.
    `language` forces one search language; by default COVER_LANGUAGES are tried in turn until one finds the song.
    `client` is only for tests. Results are cached, a miss for a day.
    """
    languages = [language] if language else list(COVER_LANGUAGES)
    title = (title or "").strip()
    if not title:
        return {"found": False}
    key = f"song4|{'+'.join(languages)}|{_norm(title)}|{_norm(artist)}"   # song4: languages changed, old misses are not reused
    cache = _load_cache()
    now = time.time()
    cached = cache.get(key)
    if cached:
        ttl = CACHE_TTL if cached["result"].get("found") else NEGATIVE_TTL
        if now - cached.get("fetched", 0) < ttl:
            return cached["result"]
    found = {"found": False, "candidates": []}
    for search_language in languages:
        try:
            search_client = client if client is not None else _search_client(search_language)
        except ImportError:
            raise RuntimeError("ytmusicapi is not installed: run  pip install ytmusicapi")
        for variant in _title_variants(title):
            try:
                results = search_client.search(f"{variant} {artist}".strip(), filter="songs", limit=10) or []
            except Exception as error:  # not cached, so the next poll can try again
                return {"found": False, "error": f"{search_language}: {error}"}
            scored = [(_score_song(result, variant, artist, duration), result) for result in results]
            best, best_score = None, 0
            for score, result in scored:
                if score > best_score:
                    best, best_score = result, score
            if best_score < MIN_COVER_SCORE:
                # The query already holds the artist, so YouTube Music's own top hit is trusted when its title is exactly
                # the one playing, even if the artist is credited differently (soundtracks, composers, "Various Artists").
                best = results[0] if results and _norm(results[0].get("title")) == _norm(variant) else None
            cover = _best_cover(best.get("thumbnails")) if best is not None else ""
            if cover:
                found = {
                    "found": True,
                    "cover": cover,
                    "album": (best.get("album") or {}).get("name", ""),
                    "title": best.get("title") or "",
                    "artist": _artist_names(best.get("artists")),
                    "language": search_language,
                }
                break
            # Shown in the dashboard's browser console, to see what was searched and what came back.
            found["candidates"] += [{"language": search_language, "title": r.get("title"),
                                     "artists": _artist_names(r.get("artists")), "score": sc} for sc, r in scored[:3]]
        if found["found"] or client is not None:   # a test client has no languages to switch between
            break
    cache[key] = {"fetched": now, "result": found}
    _save_cache(cache)
    return found
