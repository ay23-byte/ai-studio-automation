import React from 'react';
import {registerRoot, Composition, AbsoluteFill, useCurrentFrame, useVideoConfig} from 'remotion';
import {gsap} from 'gsap';

const ease = gsap.parseEase('power3.out');
const easeInOut = gsap.parseEase('power2.inOut');
const clamp = n => Math.max(0, Math.min(1, n));

const defaultPalette = {
  bg: '#0e0f14',
  bg_alt: '#1a171e',
  ink: '#f2eee6',
  paper: '#f2eee6',
  accent: '#cc302e',
  secondary: '#d4ac6a',
  muted: '#a2a6b2',
  panel: '#181a22',
  grid: '#343642',
};

function resolveTheme(styleBible) {
  const pal = styleBible?.palette || {};
  const ink = pal.ink || defaultPalette.paper;
  return {
    bg: pal.bg || defaultPalette.bg,
    bgAlt: pal.bg_alt || defaultPalette.bg_alt,
    ink,
    paper: ink,
    accent: pal.accent || defaultPalette.accent,
    secondary: pal.secondary || defaultPalette.secondary,
    muted: pal.muted || defaultPalette.muted,
    panel: pal.panel || defaultPalette.panel,
    grid: pal.grid || defaultPalette.grid,
    headlineFont:
      styleBible?.headlineFamily === 'serif'
        ? 'DejaVu Serif, Georgia, Noto Sans Devanagari, serif'
        : 'Noto Sans Devanagari, Noto Sans, sans-serif',
  };
}

function Motion({scene, words, syncEvents, styleBible}) {
  const frame = useCurrentFrame();
  const {fps, width, height, durationInFrames} = useVideoConfig();
  const palette = resolveTheme(styleBible);
  const unit = Math.min(width, height);
  const progress = clamp(frame / Math.max(1, durationInFrames - 1));
  const reveal = (i = 0) =>
    ease(clamp((frame - i * 3) / Math.max(1, Math.min(fps * 0.75, durationInFrames - 1 - i * 3))));
  // Narration-driven reveals: when syncEvents bind scene labels to the words
  // that explain them, each element appears at its narrated onset frame and
  // is emphasized exactly while its words are spoken (explains, not decorates).
  const eventByLabel = {};
  (syncEvents || []).forEach(ev => { eventByLabel[ev.label] = ev; });
  const labelOnsetFrame = (i) => {
    const ev = eventByLabel[scene.labels[i]];
    if (!ev || !words || !words[ev.wordIndex]) return null;
    return words[ev.wordIndex].startFrame;
  };
  const labelNarratedNow = (i) => {
    const ev = eventByLabel[scene.labels[i]];
    return !!(ev && focus === ev.wordIndex);
  };
  const max = Math.max(1, ...scene.values);
  const peakIdx = scene.values.indexOf(Math.max(...scene.values));
  const count = scene.labels.length;
  const compact = count > 5;
  const size = unit * (compact ? 0.027 : 0.036);
  const rowGap = unit * (compact ? 0.01 : 0.02);
  const active = words?.findIndex(w => frame >= w.startFrame && frame < w.endFrame) ?? -1;
  const latest = words?.reduce((n, w, i) => (frame >= w.startFrame ? i : n), -1) ?? -1;
  const focus = active >= 0 ? active : latest;
  const pageStart = Math.max(0, Math.floor(focus / 6) * 6);

  // Animate graphic layer only; keep spoken-word caption panel rock-steady.
  const edgeFrames = Math.max(1, Math.min(Math.round(fps * 0.35), Math.floor(durationInFrames / 4)));
  const enter = ease(clamp(frame / edgeFrames));
  const leave = ease(clamp((durationInFrames - 1 - frame) / edgeFrames));
  const envelope = Math.min(enter, leave);
  const drift = 1 + 0.024 * easeInOut(progress);
  const titleSize = unit * (scene.title.length > 48 ? 0.046 : 0.06);

  // Deterministic SVG line path for chart/line scenes
  const renderLineChart = () => {
    const chartW = width * 0.78;
    const chartH = height * 0.38;
    const pts = scene.values.map((v, i) => ({
      x: (i / Math.max(1, count - 1)) * chartW,
      y: chartH - (v / max) * (chartH * 0.88),
      v,
      label: scene.labels[i],
    }));
    const lineD = pts.map((p, i) => `${i === 0 ? 'M' : 'L'} ${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(' ');
    const areaD = `${lineD} L ${chartW.toFixed(1)} ${chartH.toFixed(1)} L 0 ${chartH.toFixed(1)} Z`;
    const clipW = chartW * ease(clamp(progress * 1.2));
    return (
      <svg width={chartW} height={chartH + unit * 0.06} viewBox={`0 0 ${chartW} ${chartH + unit * 0.06}`} style={{overflow: 'visible'}}>
        <defs>
          <clipPath id="revealClip"><rect x="0" y="-40" width={clipW} height={chartH + 80} /></clipPath>
          <linearGradient id="areaGrad" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={palette.accent} stopOpacity="0.32" />
            <stop offset="100%" stopColor={palette.accent} stopOpacity="0.02" />
          </linearGradient>
        </defs>
        {[0, 0.25, 0.5, 0.75, 1].map(g => (
          <line key={g} x1="0" x2={chartW} y1={chartH * g} y2={chartH * g} stroke={palette.grid} strokeOpacity="0.5" strokeWidth="1" />
        ))}
        <g clipPath="url(#revealClip)">
          <path d={areaD} fill="url(#areaGrad)" />
          <path d={lineD} fill="none" stroke={palette.accent} strokeWidth={Math.max(3, unit * 0.005)} strokeLinejoin="round" />
        </g>
        {pts.map((p, i) => {
          if (p.x > clipW + 2) return null;
          return (
            <g key={i}>
              <circle cx={p.x} cy={p.y} r={unit * 0.008} fill={palette.bg} stroke={palette.accent} strokeWidth="3" />
              <text x={p.x} y={chartH + unit * 0.036} fill={palette.muted} fontSize={unit * 0.02} textAnchor="middle">{p.label}</text>
            </g>
          );
        })}
      </svg>
    );
  };

  return (
    <AbsoluteFill
      style={{
        background: `linear-gradient(135deg, ${palette.bg}, ${palette.bgAlt})`,
        color: palette.paper,
        fontFamily: 'Noto Sans Devanagari, Noto Sans, sans-serif',
        padding: unit * 0.075,
        justifyContent: 'center',
        gap: unit * 0.028,
      }}>
      <div style={{position: 'absolute', top: 0, left: 0, right: 0, height: Math.max(6, unit * 0.008), background: palette.accent}} />
      <div
        style={{
          display: 'flex',
          flexDirection: 'column',
          gap: unit * 0.026,
          opacity: words ? envelope : 1,
          transform: words
            ? `translateY(${(1 - enter) * unit * 0.02 - (1 - leave) * unit * 0.012}px) scale(${drift})`
            : undefined,
          transformOrigin: 'center center',
        }}>
        <div style={{height: Math.max(4, unit * 0.006), width: unit * 0.24 * reveal(), background: palette.accent}} />
        <div style={{fontFamily: palette.headlineFont, fontSize: titleSize, lineHeight: 1.18, fontWeight: 700, opacity: reveal(), overflowWrap: 'anywhere'}}>
          {scene.title}
        </div>
        {(scene.kind === 'line' || scene.kind === 'chart') ? renderLineChart() : (
          <div style={{display: 'flex', flexDirection: 'column', gap: rowGap}}>
            {scene.labels.map((label, i) => {
              const onsetFrame = labelOnsetFrame(i);
              const p = onsetFrame != null
                ? ease(clamp((frame - onsetFrame) / Math.max(1, Math.min(fps * 0.75, durationInFrames - 1 - onsetFrame))))
                : reveal(i);
              const isTimeline = scene.kind === 'timeline';
              const isDiagram = scene.kind === 'diagram';
              const isPeak = i === peakIdx;
              const narratedNow = labelNarratedNow(i);
              const barColor = (isPeak || narratedNow) ? palette.accent : palette.secondary;
              return (
                <div
                  key={i}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: unit * 0.018,
                    opacity: p,
                    transform: `translateY(${(1 - p) * unit * 0.02}px) scale(${narratedNow ? 1.045 : 1})`,
                    transformOrigin: 'left center',
                    minWidth: 0,
                  }}>
                  {(isTimeline || isDiagram) && (
                    <div
                      style={{
                        flexShrink: 0,
                        width: unit * 0.042,
                        height: unit * 0.042,
                        border: `2px solid ${(isPeak || narratedNow) ? palette.accent : palette.secondary}`,
                        borderRadius: isTimeline ? '50%' : 6,
                        display: 'grid',
                        placeItems: 'center',
                        fontSize: unit * 0.02,
                        fontWeight: 700,
                        color: (isPeak || narratedNow) ? palette.accent : palette.secondary,
                        background: palette.panel,
                      }}>
                      {i + 1}
                    </div>
                  )}
                  <div
                    style={{
                      flex: 1,
                      minWidth: 0,
                      fontSize: size,
                      lineHeight: 1.24,
                      overflowWrap: 'anywhere',
                      background: isDiagram ? palette.panel : 'transparent',
                      borderLeft: isDiagram ? `3px solid ${barColor}` : undefined,
                      padding: isDiagram ? unit * 0.012 : 0,
                      borderRadius: isDiagram ? 4 : 0,
                    }}>
                    {label}
                    {scene.kind === 'bars' && (
                      <>
                        <span style={{color: isPeak ? palette.ink : palette.muted, fontWeight: isPeak ? 700 : 400}}>
                          {' '}— {Math.round(scene.values[i] * p * 100) / 100}
                        </span>
                        <div style={{height: Math.max(8, unit * 0.012), background: palette.grid, borderRadius: 4, marginTop: unit * 0.006, overflow: 'hidden'}}>
                          <div style={{height: '100%', background: barColor, width: `${(p * scene.values[i] / max) * 100}%`, borderRadius: 4}} />
                        </div>
                      </>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
      {words && focus >= 0 && (
        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            gap: unit * 0.009,
            padding: unit * 0.02,
            background: palette.panel,
            borderRadius: unit * 0.012,
            borderLeft: `4px solid ${palette.accent}`,
            fontSize: unit * 0.032,
            lineHeight: 1.35,
            overflowWrap: 'anywhere',
          }}>
          {words.slice(pageStart, pageStart + 6).map((word, j) => {
            const i = pageStart + j;
            const p = ease(clamp((frame - word.startFrame + 1) / Math.max(1, Math.min(4, word.endFrame - word.startFrame))));
            const speaking = i === active;
            return (
              <span
                key={i}
                style={{
                  opacity: frame < word.startFrame ? 0 : p,
                  color: speaking ? palette.accent : palette.paper,
                  fontWeight: speaking ? 700 : 400,
                  transform: `translateY(${(1 - p) * unit * 0.012}px)`,
                }}>
                {word.text}
              </span>
            );
          })}
        </div>
      )}
    </AbsoluteFill>
  );
}

const defaults = {scene: {kind: 'text', title: 'Preview', labels: ['Motion graphics'], values: [1], seconds: 2}, vertical: false};
function Root() {
  return (
    <Composition
      id="StudioMotion"
      component={Motion}
      durationInFrames={48}
      fps={24}
      width={1920}
      height={1080}
      defaultProps={defaults}
      calculateMetadata={({props}) => ({
        durationInFrames: Math.round(props.scene.seconds * 24),
        width: props.vertical ? 1080 : 1920,
        height: props.vertical ? 1920 : 1080,
      })}
    />
  );
}
registerRoot(Root);
