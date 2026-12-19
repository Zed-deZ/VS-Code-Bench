# Video authoring environment

This benchmark runs replayable source in a Linux Docker container. All video clients and answering modes receive the same installed-library inventory and command paths. The runtime manifest is authoritative for versions, limits and input/output paths. Use POSIX paths and UTF-8; do not use PowerShell or host-specific dependency paths. Do not install packages or fetch executables in a submission.

The container is offline and has no model credentials. Tool-assisted video generation may obtain registered assets through the separately supplied asset tools; that permission never gives rendered code network access. Editing has only its registered public inputs. Pretrained auxiliary vision models are disabled in the default benchmark. Their absence is not permission to download or invoke them.

## Remotion and Three.js

Use the registered Node, Remotion CLI and Chromium executables. Register a React root and Composition with the task dimensions, rational FPS and frame count. Use frame-relative state and the framework's asynchronous readiness mechanisms. Supply all source and project configuration needed for replay.

For Remotion CLI, select the registered browser using the option specified in the runtime instructions above. Use --image-format=png with --pixel-format=yuv420p and the required H.264 codec; do not rely on JPEG intermediate frames. Software WebGL is available with --gl=swangle. The executor does not add these options to a model command.

Three.js, @remotion/three and @react-three/fiber are installed at the versions in the runtime inventory. ThreeCanvas is an optional integration; DOM, SVG, Canvas and direct frame rendering remain valid choices. Common Node packages are reachable through /work/node_modules or NODE_PATH; p5 and p5.brush are also available through /work/native_node_modules.

## HyperFrames

The registered hyperframes executable uses the installed Chromium selected by HYPERFRAMES_BROWSER_PATH. Telemetry and update checks are disabled. Native export is hyperframes render PROJECT_DIR --output OUTPUT --fps FPS --workers 1 --quality standard --no-browser-gpu. Set the composition's dimensions, duration and FPS to the task values; the example worker setting is not an extra benchmark effort limit.

Use editable HTML with data-composition-id and declared metadata. GSAP 3.13.0 is available locally at /opt/addons/node_modules/gsap/dist/gsap.min.js; register a paused seekable timeline in window.__timelines when using GSAP. GSAP is optional. For a deliberately timeline-free composition, use data-no-timeline and still implement deterministic seeking and readiness as needed. Do not load CDN scripts or animate against uncontrolled wall-clock time. Retain every source file required for replay.

## Blender

Use the registered blender executable: Blender 4.5.14 LTS, with its matching bpy API. Scene, compositor and sequencer paths are available. Use --background --factory-startup --python SCRIPT and an explicit CPU thread setting within the container budget. Set dimensions, frame rate, frame range, colors and output encoding explicitly.

CPU Cycles is the tested rendering path. GPU acceleration is not promised by this portable environment. Geometry is optional: the pipeline is chosen by the task and the submitted code. Submitted source must rebuild any scene and intermediates from the registered inputs; no undeclared .blend files or embedded binary payloads.

## Pixel processing, audio and completion

The declared Python includes Pillow, NumPy and OpenCV. FFmpeg/ffprobe support local video and audio processing. Other libraries are available only when listed in the runtime manifest; framework support does not imply every integration package is installed.

Use the task's exact output specification, source rational timing, audio policy and required attachments. Assembly and ordering tasks may require solution.json in addition to their MP4. Framework choice does not remove those obligations. Render and wait for all work before the command exits. Single-turn has one answer with no tools or correction; tool-assisted uses the supplied task tools and final-submission rules. No runtime instruction adds model turns, changes an output specification or supplies a task solution.


## FFmpeg 4.4 compatibility and exact timing

The installed FFmpeg version is part of the frozen runtime. In the verified 4.4.2 build, applying an fps filter after video concatenation can drop a terminal frame: a trusted two-clip test with 30 + 30 frames produced 59. Normalize each clip's frame rate and timebase before concatenation, reset each clip's timestamps, then set the encoded output rate explicitly. For two equally sized 25 fps inputs, the tested filter is:

    [0:v]fps=25,settb=AVTB,setpts=PTS-STARTPTS[v0];[1:v]fps=25,settb=AVTB,setpts=PTS-STARTPTS[v1];[v0][v1]concat=n=2:v=1:a=0[v]

Map [v] and encode video using -r 25 -vsync cfr -an -c:v libx264 -pix_fmt yuv420p. Replace the illustrative rate with the task's rational rate and plan its exact frame count. This example is not a solution to any task.

A tested audio path is to complete the video-only encode, prepare the intended audio timeline independently, then mux with explicit mappings (-map 0:v:0 -map 1:a:0) and the intended duration. Do not rely on -shortest together with a frame-limited video encode to guarantee all expected audio packets and frames. Audio preservation, timing, and any deliberate speed changes remain the author's responsibility. Never pad, truncate or copy frames merely to hide a missing scene.

When using tool-assisted mode, inspect actual frame count, duration and audio streams with ffprobe, and decode all video/audio streams. In single-turn mode these facts must be planned in the one submitted pipeline; no feedback or second model attempt is available. The benchmark does not rewrite a submitted command. This is a verified compatibility recipe, not a claim that the FFmpeg binary or all possible filter graphs have been repaired.
