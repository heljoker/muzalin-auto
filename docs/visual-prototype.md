# Portrait scene diagrams

The prototype adds original ASS diagrams for a process, a comparison, or three
layers. A small allowlist supplies symbols for air, coils, rooms, heaters, pumps,
fins, and fluid. Text and symbols describe a scene already present in the script.
Templates do not infer a device's design or generate new factual claims.

Enable with thematic_diagrams: true for isolated review. The stock path takes
precedence when a clip is available. Scenes without valid diagram metadata retain
the existing fallback, and the Long path is unchanged. The same narration
timeline and kinetic captions are retained, with captions placed below diagrams.

Generate the silent comparison with python -B tools/visual_mock.py NEW_DIRECTORY.
Both sides show the same three synthetic heat-pump scenes. The old version is on
the left. Review at phone size with audio and representative stock footage before
enabling it in production. This is a proof of concept for supported diagram types.
