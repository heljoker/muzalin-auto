# Zigbee technical 3D pilot

Use Node 22 or newer, Chromium with software WebGL, FFmpeg and ffprobe.
Run `npm ci`, then `CHROMIUM_PATH=/path/to/chromium node render.mjs`.
`PILOT_OUTPUT` selects the output directory. Add `--preview-frames` to inspect the scene without encoding the video.

The command exports an MP4, contact sheet, device catalog and verification JSON.
The browser renders each of the 300 frames at 1080 × 1920. The video is silent.
The GLB contains original procedural geometry for this pilot. There are no borrowed
meshes, footage or textures. The device IDs and power roles are embedded as glTF
extras. Three.js and Puppeteer are separately licensed MIT and Apache 2.0,
respectively. The supplied style reference is not bundled or used as texture.

The pilot models an illustrative two-route Zigbee topology. A battery switch
originates commands. Two mains-powered routers can relay them. The first delivery
lights the lamp. The lamp stays lit when the first route breaks. A second command
travels through the alternate router and turns it off only after delivery.
This demonstrates the dependency on a working route, without modeling Zigbee
packet timing, acknowledgments or route discovery over the radio.
