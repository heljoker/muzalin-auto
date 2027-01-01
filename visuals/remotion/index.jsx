import React from 'react';
import {Insert} from './Mechanisms';
import {FloatSwitch} from './FloatSwitch';
import {AbsoluteFill, Composition, Freeze, Img, OffthreadVideo, Sequence, interpolate,
  registerRoot, staticFile, useCurrentFrame, useVideoConfig} from 'remotion';

// Move a single registered cel about its joint. The plate never moves.
// Keep a fixed pivot and scale so neither the neck nor the elbow drifts.
function gesture(motion, active, eased, ratio) {
  const sign = motion.reverse ? -1 : 1;
  const arc = Math.sin(Math.PI * eased);
  const hinge = (x, y, limit, angle) => {
    // Scale around the box center, then rotate around the registered joint.
    // Reserve room for the farthest corner even on a wide landscape cel.
    const reach = Math.max(y/ratio, (1-x)*ratio);
    const scale = 1 / (1 + 2*reach*Math.sin(limit*Math.PI/180));
    const offset = p => (50-p*100)*(1-scale);
    return {
      transformOrigin:`${100*x}% ${100*y}%`,
      transform:`translate(${offset(x)}%,${offset(y)}%) scale(${scale}) rotate(${sign*angle}deg)`,
    };
  };
  switch (motion.kind) {
    case 'character_nod':
      return hinge(.5, .85, 16, 16*arc - 2*eased);
    case 'character_lean':
      return hinge(.5, .9, 14, 13*eased + 3*arc);
    case 'hand_point':
      return hinge(.2, .7, 21, -21*eased - 5*arc);
    case 'hand_reach':
      return {transform:`translate(${sign*28*(eased-.5)}%,${-6*arc}%) scale(.70)`};
    case 'object_lift':
      return {transform:`translate(${sign*7*arc}%,${34*(.5-eased)}%) scale(.65)`};
    case 'object_turn':
      return hinge(.5, .75, 17, 34*(eased-.5));
    case 'character_blink': {
      const t = Math.min(1, active / (motion.blinkFrames - 1));
      const closed = Math.min(1, t/.32, (1-t)/.52);
      return {clipPath:`inset(0 0 ${100*(1-closed)}% 0)`};
    }
    default:
      return null;
  }
}

function Mechanism({motion, frames}) {
  const frame = useCurrentFrame();
  const {fps,width,height} = useVideoConfig();
  if (motion.kind === 'hold') return null;
  if (motion.kind === 'mechanism') return motion.rig.type === 'float_switch'
    ? <FloatSwitch rig={motion.rig}/> : <Insert motion={motion} frame={frame} fps={fps}/>;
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
  // The approved box is the full travel envelope. Keep the sprite inside it.
  const travel = {
    move_up:[0,1-eased], move_down:[0,eased], move_left:[1-eased,0], move_right:[eased,0],
    open:[0,1-eased], close:[0,eased], explode:[eased,0],
  }[motion.kind];
  const pivot = motion.kind === 'pivot';
  // Reveal the isolated cel without moving the background or the camera.
  const edge = 126 * eased;
  const reveal = [
    `polygon(0 0, ${edge}% 0, ${edge-26}% 100%, 0 100%)`,
    `circle(${72*eased}% at 50% 50%)`,
    `inset(${100*(1-eased)}% 0 0 0)`,
    `inset(0 ${50*(1-eased)}% 0 ${50*(1-eased)}%)`,
  ][motion.variant ?? 0];
  const wipe = motion.kind === 'cutaway';
  const vertical = ['move_up','move_down','open','close'].includes(motion.kind);
  const opacity = motion.kind === 'pulse' ? .6 - .4*Math.cos(4*Math.PI*active/fps) : 1;
  return <>
    <div style={{position:'absolute',left:`${x}%`,top:`${y}%`,width:`${w}%`,height:`${h}%`,
      overflow:'hidden',borderRadius:rotary ? '50%' : 0}}>
      <Img src={staticFile(motion.file)} style={{
        position:'absolute', left:0, top:0, objectFit:'contain', opacity,
        width:travel && !vertical ? '60%' : '100%', height:travel && vertical ? '60%' : '100%',
        clipPath:motion.kind === 'reveal' ? reveal : wipe ? `inset(0 ${100*(1-eased)}% 0 0)` : undefined,
        transformOrigin:pivot ? '25% 50%' : 'center',
        transform:travel ? `translate(${travel[0]*200/3}%,${travel[1]*200/3}%)`
          : pivot ? `scale(.62) rotate(${(motion.reverse ? -1 : 1)*45*eased}deg)`
          : rotary ? `scaleX(${ratio}) rotate(${turn}deg) scaleX(${1/ratio})`
          : `translateX(${shift}%) scale(${scale})`,
        ...gesture(motion, active, eased, ratio)}} />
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
    {motion?.director_version === 6
      ? <Freeze frame={0}><OffthreadVideo src={staticFile(file)} muted
          style={{width:'100%',height:'100%',objectFit:'cover'}} /></Freeze>
      : <OffthreadVideo src={staticFile(file)} muted
          style={{width:'100%',height:'100%',objectFit:'cover',
            transform:lead || motion ? 'none' : `scale(1.016) translateX(${direction*travel}%)`}} />}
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
