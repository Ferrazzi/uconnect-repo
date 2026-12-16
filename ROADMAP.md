# UConnect Server — Roadmap

Last updated: 2026-12-15

## Current Versions
| App | Version |
|-----|---------|
| UConnect Download | 0.4.5 |
| UConnect Note | 0.3.3 |
| UConnect Foto | 0.1.4 |
| UConnect Video | 0.4.0 |

---

## Phase A — Audit & Bug Fixes

### Download Server 0.4.5
- 🟢 HTTP/HTTPS download queue with resume
- 🟢 Torrent/magnet support via Transmission RPC
- 🟢 MEGA public file downloads
- 🟢 Browser verification flow
- 🟢 Folder destination picker
- 🟢 Responsive Umbrel-inspired UI
- 🟢 i18n (English + Italian)
- 🟢 Optional UConnect credentials (scrypt)
- 🟢 8 unit tests passing
- 🟢 MEGA sidecar persistent state (npm ci runs only when package-lock.json changes)

### Note Server 0.3.3
- 🟢 Notes with title/body/tags/groups/contacts/media
- 🟢 Checklist migration
- 🟢 Trash/restore/purge with attachment cleanup
- 🟢 Atomic writes (fsync)
- 🟢 Responsive Umbrel-inspired UI
- 🟢 i18n (English + Italian)
- 🟢 5 unit tests passing

### Foto Server 0.1.4
- 🟢 Upload sync with SHA256 verification
- 🟢 Duplicate detection
- 🟢 Timeline by day/month/year
- 🟢 Folder-based and virtual albums
- 🟢 Favorites and trash
- 🟢 Search
- 🟢 Views: Photos, Videos, Live, Screenshots, Panoramas, 360°
- 🟢 Memories (one per month)
- 🟢 Web upload with drag-and-drop
- 🟢 Photo thumbnails via Pillow (560px cached)
- 🟢 Basic EXIF extraction
- 🟢 Responsive Umbrel-inspired UI
- 🟢 i18n (English + Italian)
- 🟢 Pillow + pillow-heif persistent runtime cache (installs once, survives restarts)
- 🟢 HEIC/HEIF support via pillow-heif
- 🟢 `tmdb.svg` conditionally included (no 404 on Photos-only instances)
- 🟢 NFO year parsed as integer
- 🟢 6 new tests (albums, views, search, tmdb.svg, plus shared runtime check)
- 🔴 No video thumbnails (FFmpeg not available)
- ⚪ No GPS map view
- ⚪ No EXIF info panel in viewer
- ⚪ No slideshow
- ⚪ No multi-select
- ⚪ No pinch-to-zoom in viewer
- ⚪ No configurable cache limit
- ⚪ No "on this day" memories
- ⚪ No duplicate detection UI

### Video Server 0.2.0
- 🟢 Catalog with categories (movies, TV, personal)
- 🟢 TMDB integration (search, match, batch) — also for series
- 🟢 NFO parsing
- 🟢 Episode detection (S01E01) with auto-grouping into series
- 🟢 Series/season/episode DB hierarchy (`series` table + `series_id`/`season_num`/`episode_num` on items)
- 🟢 Auto-grouping: episodes extracted from filenames, grouped by series title
- 🟢 Series browsing: list all series, series detail with seasons, season episodes
- 🟢 Genre and year filters via `/api/genres` and `/api/years`
- 🟢 Recently added section via `/api/recent`
- 🟢 Watched/unwatched state (computed from position >= 90% of duration)
- 🟢 Next episode logic via `/api/items/<id>/next`
- 🟢 TMDB series metadata (match whole series, poster/backdrop/overview/genres)
- 🟢 Playback position/duration tracking
- 🟢 Favorites and search
- 🟢 Local poster/art discovery
- 🟢 Direct file streaming (Range requests)
- 🟢 Responsive Umbrel-inspired UI with series navigation
- 🟢 i18n (English + Italian)
- 🟢 7 new tests (series grouping, next episode, watched state, recently added, genres/years)
- ⚪ No FFmpeg/FFprobe integration
- ⚪ No transcoding or HLS streaming
- ⚪ No video thumbnails
- ⚪ No subtitle support
- ⚪ No track selection
- ⚪ No collections

---

## Phase B — Android Verification (0.4.3)
- 🟢 Native Java UI with custom views
- 🟢 Dashboard, file manager, notes, downloads
- 🟢 Photo/video sync with SHA256 and JobScheduler
- 🟢 SAF folder selection
- 🟢 Bidirectional sync (upload, download, both)
- 🟢 Configurable interval and constraints
- 🟢 Cinema detail page (poster, cast, metadata)
- 🟢 Drawer with 4 groups
- 🟢 15+ regression tests
- 🟢 Incremental hash caching (fixed in Phase A)
- 🟡 VideoView instead of ExoPlayer/Media3
- ⚪ No gallery timeline in Photos
- ⚪ No albums, trash, EXIF, GPS map, slideshow
- ⚪ No series/season grouping
- ⚪ No HLS/transcoding support
- ⚪ No subtitle/track selection
- ⚪ No PiP
- ⚪ No offline downloads

---

## Phase C — Foto Sync Optimization
- 🟢 Incremental SHA256 indexing (skip unchanged files by mtime+size) — done in Phase A
- 🟢 Persistent Pillow + pillow-heif runtime cache — done in Phase A
- 🟢 HEIC/HEIF full support — done in Phase A
- 🟢 Android incremental sync with hash cache — done in Phase A
- 🟢 FFmpeg video thumbnail generation — done in Phase E
- 🟢 Sync progress: running/total/done/category tracked live, API at /api/scan/progress
- 🟢 Scan log: last 50 scans with duration, added/removed/errors, API at /api/scan/log
- 🟢 Conflict resolution: mtime/size change detection during SHA computation skips corrupted files
- 🟢 Configurable cache limit (MB) for thumbnails, auto-cleanup after scan

---

## Phase D — Video 0.2.0 (Catalog) — DONE
- 🟢 Series/season/episode DB hierarchy
- 🟢 Season screens and episode lists
- 🟢 Series auto-grouping from filenames
- 🟢 TMDB for series (whole-series metadata)
- 🟢 Genre and year filters
- 🟢 Watched/unwatched state
- 🟢 Continue watching with next episode
- 🟢 Recently added section
- 🟢 Homepage with series, continue watching and recently added
- ⚪ Cast and crew pages
- ⚪ Collections
- ⚪ Multiple typed libraries

---

## Phase E — Video 0.2.1 (FFmpeg Engine) — DONE
- 🟢 FFmpeg/FFprobe in Docker via apk install to persistent /data/runtime (with tmpfs)
- 🟢 Media analysis via ffprobe (codec, resolution, bitrate, fps, audio/subtitle tracks)
- 🟢 Automatic video thumbnails via ffmpeg (560px, cached)
- 🟢 Media info cached in `media_info` column, served via `/api/items/<id>/info`
- 🟢 Video thumbnails served via `/thumb/<id>` with fallback to local poster art
- 🟢 Frontend: "Media info" button in video detail, art fallback to ffmpeg thumbnail
- 🟢 3 new tests (probe, thumb fallback, media_info column)

---

## Phase F — Video 0.3.0 (Streaming) — DONE
- 🟢 HLS streaming via FFmpeg transcoding (libx264/aac, 6s segments)
- 🟢 Direct Play for mp4/m4v/webm, HLS transcode for mkv/avi/ts/etc.
- 🟢 StreamManager: session creation, eviction (5min idle), max 3 concurrent
- 🟢 API: GET/POST `/api/items/<id>/stream`, POST `/stream-stop`
- 🟢 HLS segment serving at `/stream/<id>/master.m3u8` and `/stream/<id>/seg_*.ts`
- 🟢 Frontend: hls.js player with auto-fallback to native HLS (Safari) or direct play
- 🟢 Session cleanup on player close, resume position saved
- 🟢 2 new streaming tests (direct info, HLS info)

---

## Phase G — Video 0.4.0 (Advanced Player) — DONE (Server)
- 🟢 Subtitle discovery: scan adjacent .srt/.vtt/.ass/.ssa files by video name + language suffix
- 🟢 SRT→WebVTT conversion (comma→dot timestamps, WEBVTT header)
- 🟢 ASS/SSA→WebVTT conversion (strip formatting tags, parse Dialogue lines)
- 🟢 Subtitle serving at `/sub/<id>/<filename>` with text/vtt content type
- 🟢 API: GET `/api/items/<id>/subtitles` lists available subtitle files
- 🟢 Browser player: `<track>` elements auto-loaded, native browser subtitle picker
- 🟢 2 new subtitle tests (discovery, SRT→VTT conversion)
- ⚪ ExoPlayer/Media3 on Android (android-app repo)
- ⚪ PiP on Android (android-app repo)

---

## Phase H — Premium Features
- 🟢 Offline downloads (Android: SQLite + local playback)
- 🟢 User profiles (server: CRUD, PIN, avatar colors)
- 🟢 Parental controls (server: max_rating per profile)
- 🟢 Android TV (Leanback BrowseSupportFragment, D-pad navigation, ExoPlayer)

---

## Progress: Phase A–H fully complete (server + Android + TV). All phases done.
