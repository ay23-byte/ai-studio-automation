// Drive the same fixed layout from Motion Canvas Core or HyperFrames. No user HTML.
import {readFileSync, writeFileSync, copyFileSync} from 'node:fs';
import {spawn, spawnSync} from 'node:child_process';
import {once} from 'node:events';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {build} from 'esbuild';
import puppeteer from 'puppeteer-core';

const root=fileURLToPath(new URL('.',import.meta.url));
const [folder,driver,output,ffmpeg]=process.argv.slice(2);
const source=readFileSync(join(folder,'scene.json'));
const {width,height,frames}=JSON.parse(source);
const duration=frames/30;
const hf=driver==='hyperframes';
const code=hf?`<script src="./gsap.min.js"></script>
<script>const clock={position:0};
window.__timelines={studio:gsap.timeline({paused:true}).to(clock,{
position:1,duration:${duration},ease:"none",onUpdate:()=>draw(clock.position)})};</script>`:'';
const html=readFileSync(join(root,'layout.html'),'utf8')
  .replaceAll('WIDTH',width).replaceAll('HEIGHT',height).replace('DURATION',duration)
  .replace('DRIVER',code).replace('PAYLOAD',source.toString('base64'));
const exe=process.env.HYPERFRAMES_BROWSER_PATH;
if(!exe)throw Error('Set HYPERFRAMES_BROWSER_PATH to an installed Chrome binary');
if(hf){
  copyFileSync(join(root,'node_modules/gsap/dist/gsap.min.js'),join(folder,'gsap.min.js'));
  writeFileSync(join(folder,'index.html'),html);
  const result=spawnSync(process.execPath,[join(root,'node_modules/hyperframes/bin/hyperframes.mjs'),
    'render',folder,'--fps','30','--workers','1','--no-browser-gpu','--output',output],
    {stdio:'inherit',env:{...process.env,HYPERFRAMES_NO_TELEMETRY:'1',DO_NOT_TRACK:'1',CI:'1'}});
  if(result.status!==0)throw Error('HyperFrames render failed');
}else{
  const bundle=await build({stdin:{resolveDir:root,contents:`
    import {startPlayback,threads,tween} from '@motion-canvas/core';
    startPlayback({deltaTime:1/30});
    const task=threads(function*(){yield* tween(${duration},p=>window.draw(p))});
    window.step=()=>task.next().done;`},write:false,bundle:true});
  const browser=await puppeteer.launch({executablePath:exe,
    args:['--disable-gpu','--disable-background-networking','--disable-dev-shm-usage']});
  let ff;
  try{
    const page=await browser.newPage();
    await page.setOfflineMode(true);
    await page.setViewport({width,height});
    await page.setContent(html);
    await page.addScriptTag({content:bundle.outputFiles[0].text});
    await page.evaluate(()=>document.fonts.ready.then(()=>true));
    ff=spawn(ffmpeg,['-loglevel','error','-y','-f','image2pipe','-framerate','30','-i','pipe:0',
      '-c:v','libx264','-pix_fmt','yuv420p','-threads','3','-crf','20','-preset','veryfast',output],
      {stdio:['pipe','inherit','inherit']});
    const done=once(ff,'close');
    for(let i=0;i<frames;i++){
      if(await page.evaluate(()=>window.step()))throw Error('Unexpected end of animation');
      if(!ff.stdin.write(await page.screenshot({type:'jpeg',quality:96})))await once(ff.stdin,'drain');
    }
    ff.stdin.end();
    if((await done)[0]!==0)throw Error('FFmpeg encode failed');
  }finally{
    if(ff && ff.exitCode===null)ff.kill();
    await browser.close();
  }
}
