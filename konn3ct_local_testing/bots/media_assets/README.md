# Custom Media Assets (Option C)

By default, Konn3ct load-test bots render rich built-in animated visuals for both camera video feeds (animated presenter avatar + bot identity + live overlay) and screen shares (animated presentation deck + live telemetry charts + moving cursor).

If you want bots to stream custom video files or images instead, simply place files in this folder using the naming convention below:

## Camera Feeds
- `camera.mp4` (or `.webm`, `.mov`, `.mkv`, `.png`, `.jpg`, `.jpeg`) — used by all camera-publishing bots.
- `camera_1.mp4`, `camera_2.mp4`, ... (or `camera_<bot_id>.png`) — matched by bot ID (or round-robin across numbered/named `camera*` files).

## Screen Shares
- `screen.mp4` (or `.webm`, `.mov`, `.mkv`, `.png`, `.jpg`, `.jpeg`) — used by screen-sharing bots.
- `screen_2.mp4` (or `screen_<bot_id>.png`) — matched by bot ID (or round-robin across `screen*` files).

Videos loop continuously over WebRTC with a subtle live timestamp badge overlaid so you can verify frame fluidity in real time.
