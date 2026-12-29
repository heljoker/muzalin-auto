import React, {useLayoutEffect, useRef} from 'react';
import {Composition, registerRoot, useCurrentFrame} from 'remotion';
import './scene.mjs';

const canvas = document.querySelector('canvas');

function ZigbeeFrame({artDemo = false}) {
  const frame = useCurrentFrame();
  const viewport = useRef(null);
  useLayoutEffect(() => {
    viewport.current.append(canvas);
    return () => canvas.remove();
  }, []);
  useLayoutEffect(() => {
    window.renderPilot(artDemo && frame >= 54 ? frame + 156 : frame);
  }, [frame, artDemo]);
  return <div ref={viewport} style={{width: '100%', height: '100%', overflow: 'hidden'}} />;
}

function Bench() {
  return <>
    <Composition id="ZigbeeBench" component={ZigbeeFrame}
      durationInFrames={300} fps={30} width={1080} height={1920} />
    <Composition id="ZigbeeArtDemo" component={ZigbeeFrame} defaultProps={{artDemo: true}}
      durationInFrames={144} fps={30} width={1080} height={1920} />
  </>;
}

registerRoot(Bench);
