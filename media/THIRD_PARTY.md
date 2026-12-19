# Third-party material

The root Apache-2.0 license applies to the unified executor and release tooling. Original question packages and their source-specific assets retain their original terms.

- `resources/image-package.tar.gz`: original Linux image distribution, including original licenses under `_project_hub/llm_visual/private_code/official_packages/` and the resvg module notice. Benchmark references are scorer inputs, never author inputs.
- `resources/generation-package.tar.gz`: original generation engine, prompts, source mappings, evaluators, and source-specific notices in `eval/upstream/`. Historical model runs and case outputs are omitted.
- `resources/editing-support.tar.gz` and `editing-large.zip`: original editing prompts, source records, and 500 public task inputs. Tiny/small use the same large archive without duplicate payloads. Source: https://huggingface.co/datasets/asd1wq/video-edit/tree/7366544d51fe9931560cf35c400f4d7039d379d7 .
- `video-renderer.tar.gz`: the shared video renderer image with Three.js 0.180.0; embedded dependency licenses are retained; bundled packages retain their embedded licenses.
- Blender 4.5.14: original Linux x64 distribution, with GPL and dependency notices in the archive; https://www.blender.org/about/license/ .
- Three.js 0.180.0: original npm archive, including its MIT license; https://www.npmjs.com/package/three/v/0.180.0 .

No general license for all source datasets is asserted. Users must consult the source notices before redistributing or using a source outside its stated conditions. Scorer weights and private references are not included.

- HyperFrames 0.8.114: Apache-2.0; bundled package retains its license.
- GSAP 3.13.0: GSAP Standard no-charge license, https://gsap.com/standard-license ; its license is retained inside the renderer. It is not relicensed under this executor's Apache-2.0 license.
- @remotion/three 4.0.532: retains Remotion's embedded license. @react-three/fiber 9.8.2 retains its embedded MIT license.
- OpenCV 5.0.0.93 wheel: retains its embedded licenses and third-party notices.
- Blender 4.5.14 LTS is provided both for isolated image rendering and inside the shared video renderer; Blender's GPL and bundled library licenses remain applicable.
