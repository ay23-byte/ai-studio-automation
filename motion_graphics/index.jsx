import React from 'react';
import {registerRoot, Composition, AbsoluteFill, useCurrentFrame, useVideoConfig} from 'remotion';
import {gsap} from 'gsap';
const ease = gsap.parseEase('power2.out');
function Motion({scene}) {
  const frame = useCurrentFrame();
  const {fps, width, durationInFrames} = useVideoConfig();
  const progress = Math.min(1, frame / Math.max(1, Math.min(fps, durationInFrames-1)));
  const max = Math.max(1, ...scene.values);
  return <AbsoluteFill style={{background:'#101827',color:'#f5f7ff',fontFamily:'sans-serif',padding:width*.08,justifyContent:'center',gap:16}}>
    <div style={{fontSize:width*.045,fontWeight:700,opacity:ease(progress),overflowWrap:'anywhere'}}>{scene.title}</div>
    {scene.labels.map((label,i)=>{
      const p=ease(Math.max(0,Math.min(1,(frame-i*2)/Math.max(1,Math.min(fps*.6,durationInFrames-1-i*2)))));
      return <div key={i} style={{fontSize:width*.024,opacity:p,transform:'translateX('+((1-p)*20)+'px)',overflowWrap:'anywhere'}}>
        {label}{scene.kind==='bars' && <><span> — {scene.values[i]}</span><div style={{height:width*.012,background:'#56d9ee',width:(p*scene.values[i]/max*100)+'%'}}/></>}
      </div>;
    })}
  </AbsoluteFill>;
}
const defaults={scene:{kind:'text',title:'Preview',labels:['Motion graphics'],values:[1],seconds:2},vertical:false};
function Root(){return <Composition id="StudioMotion" component={Motion} durationInFrames={48} fps={24} width={1920} height={1080} defaultProps={defaults} calculateMetadata={({props})=>({durationInFrames:Math.round(props.scene.seconds*24),width:props.vertical?1080:1920,height:props.vertical?1920:1080})}/>;}
registerRoot(Root);
