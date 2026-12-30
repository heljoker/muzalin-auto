import React from 'react';
import {AbsoluteFill, Composition, Img, OffthreadVideo, Sequence, interpolate,
  registerRoot, staticFile, useCurrentFrame, useVideoConfig} from 'remotion';

function Mechanism({motion, frames}) {
  const frame = useCurrentFrame();
  const {fps,width,height} = useVideoConfig();
  if (motion.kind === 'hold') return null;
  const active = Math.max(0, frame - motion.onset);
  const rotary = motion.kind === 'spin' || motion.kind === 'transfer';
  const turn = rotary && motion.spin ? active / fps * (motion.reverse ? -360 : 360) : 0;
  const [x,y,w,h] = motion.box.map(value => value * 100);
  const ratio = (w*width)/(h*height);
  const points = motion.points;
  const progress = interpolate(frame, [motion.onset, frames-3], [0,1],
                               {extrapolateLeft:'clamp',extrapolateRight:'clamp'});
  const eased = progress * progress * (3 - 2*progress);
  const scale = motion.kind === 'expand' ? .68 + .32*eased
    : motion.kind === 'contract' ? 1 - .32*eased : motion.kind === 'vibrate' ? .9 : 1;
  const shift = motion.kind === 'vibrate' ? 5*Math.sin(8*Math.PI*active/fps) : 0;
  const opacity = motion.kind === 'pulse' ? .6 - .4*Math.cos(4*Math.PI*active/fps) : 1;
  return <>
    <div style={{position:'absolute',left:`${x}%`,top:`${y}%`,width:`${w}%`,height:`${h}%`,
      overflow:'hidden',borderRadius:rotary ? '50%' : 0}}>
      <Img src={staticFile(motion.file)} style={{width:'100%',height:'100%',opacity,
        transform:rotary ? `scaleX(${ratio}) rotate(${turn}deg) scaleX(${1/ratio})`
          : `translateX(${shift}%) scale(${scale})`}} />
    </div>
    {points && <svg viewBox="0 0 1000 1000" preserveAspectRatio="none"
      style={{position:'absolute',inset:0,width:'100%',height:'100%'}}>
      <polyline points={points.map(([a,b])=>`${a*1000},${b*1000}`).join(' ')}
        fill="none" stroke="#24344B" strokeWidth={4}/>
      {progress>0 && <polyline points={points.map(([a,b])=>`${a*1000},${b*1000}`).join(' ')}
        pathLength={1} strokeDasharray={1} strokeDashoffset={1-progress}
        fill="none" stroke="#38BDF8" strokeLinecap="round" strokeWidth={3}/>}
      {progress>=1 && <circle cx={points.at(-1)[0]*1000} cy={points.at(-1)[1]*1000}
        r={7} fill="#38BDF8" stroke="#F3F6FB" strokeWidth={2}/>}
    </svg>}
  </>;
}

function Shot({file, frames, direction, lead, motion}) {
  const frame = useCurrentFrame();
  const travel = interpolate(frame, [0, Math.max(1,frames-1)], [-.45,.45],
                             {extrapolateRight:'clamp'});
  const accent = interpolate(frame,[0,Math.min(5,frames)], [0,.48],
                             {extrapolateRight:'clamp'});
  return <AbsoluteFill style={{overflow:'hidden'}}>
    <OffthreadVideo src={staticFile(file)} muted
      style={{width:'100%',height:'100%',objectFit:'cover',
        transform:lead || motion ? 'none' : `scale(1.016) translateX(${direction*travel}%)`}} />
    {motion && <Mechanism motion={motion} frames={frames} />}
    {lead && !motion && <AbsoluteFill style={{boxShadow:`inset 0 0 18px rgba(56,189,248,${accent})`,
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
