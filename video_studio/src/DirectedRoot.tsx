import React from 'react';
import {Composition} from 'remotion';
import {FPS, HEIGHT, WIDTH} from './config';
import {DirectedProps, DirectedScene, DirectedShort, directedScene} from './DirectedShort';

const scene: DirectedScene = {
  scene_id: 'scene-01', duration_seconds: 25, narration: 'Directed production preview.',
  on_screen_text: 'Directed production', purpose: 'Preview', main_visual_subject: 'Technical diagram',
  visual_composition: 'Layered diagram', animation_instructions: 'Controlled reveal',
  motion_graphics: 'Animated explanatory lines', colour_palette: ['#06080D'],
  depth_and_parallax: 'Two layers', visual_type: 'diagram', camera: 'push_in',
  transition_type: 'wipe', audio_cues: [], asset_ids: [], word_timings: [],
};

const defaultProps: DirectedProps = {
  manifest: {video: {scenes: [scene]}}, assets: {}, sceneId: 'scene-01', transitionAudio: null,
};

export const DirectedRoot: React.FC = () => (
  <Composition
    id="DirectedScene"
    component={DirectedShort}
    width={WIDTH}
    height={HEIGHT}
    fps={FPS}
    durationInFrames={25 * FPS}
    defaultProps={defaultProps}
    calculateMetadata={({props}) => {
      const typed = props as DirectedProps;
      return {durationInFrames: Math.max(1, Math.round(directedScene(typed).duration_seconds * FPS))};
    }}
  />
);
