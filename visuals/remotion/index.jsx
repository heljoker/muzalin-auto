import React from 'react';
import {AbsoluteFill, Composition, OffthreadVideo, Sequence, interpolate,
  registerRoot, staticFile, useCurrentFrame} from 'remotion';

function Shot({file, frames, direction, lead}) {
  const frame = useCurrentFrame();
  const travel = interpolate(frame, [0, Math.max(1,frames-1)], [-.45,.45],
                             {extrapolateRight:'clamp'});
  const accent = interpolate(frame,[0,Math.min(5,frames)], [0,.48],
                             {extrapolateRight:'clamp'});
  return <AbsoluteFill style={{overflow:'hidden'}}>
    <OffthreadVideo src={staticFile(file)} muted
      style={{width:'100%',height:'100%',objectFit:'cover',
        transform:lead ? 'none' : `scale(1.016) translateX(${direction*travel}%)`}} />
    {lead && <AbsoluteFill style={{boxShadow:`inset 0 0 18px rgba(56,189,248,${accent})`,
      pointerEvents:'none'}} />}
  </AbsoluteFill>;
}

function Timeline({shots}) {
  let start = 0;
  return <AbsoluteFill style={{backgroundColor:'#101827'}}>
    {shots.map((shot,i)=>{
      const from = start;
      start += shot.frames;
      return <Sequence key={shot.file} from={from} durationInFrames={shot.frames}
        name={`Shot ${i+1}`}>
        <Shot {...shot} direction={i%2 ? -1 : 1} />
      </Sequence>;
    })}
  </AbsoluteFill>;
}

const defaults = {width:1080,height:1920,fps:30,shots:[]};
registerRoot(()=><Composition id="AnimeTimeline" component={Timeline} width={1080} height={1920}
  fps={30} durationInFrames={1} defaultProps={defaults} calculateMetadata={({props})=>({
    width:props.width,height:props.height,fps:props.fps,
    durationInFrames:Math.max(1,props.shots.reduce((sum,shot)=>sum+shot.frames,0))
  })}/>);
