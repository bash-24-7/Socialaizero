import React from 'react';
import {Composition} from 'remotion';
import {FPS, HEIGHT, WIDTH} from './config';
import {computeLayout, NewsShort, NewsShortProps} from './NewsShort';
import {DirectedRoot} from './DirectedRoot';
import {JobShort, JobProps} from './JobShort';
import defaultProps from './props.json';

const jobDefaults: JobProps = {
  scenes: [{scene_id: 'scene-01', duration_seconds: 32, narration: 'Preview.', on_screen_text: 'Preview', main_visual_subject: 'Preview', visual_type: 'typography', camera: 'static', transition_type: 'fade', word_timings: []}],
  totalFrames: 960, music_audio: 'bg_music.mp3', pop_audio: 'pop.mp3',
};

const initial = defaultProps as unknown as NewsShortProps;

export const RemotionRoot: React.FC = () => (
  <>
    <Composition
      id="NewsShort"
      component={NewsShort}
      width={WIDTH}
      height={HEIGHT}
      fps={FPS}
      durationInFrames={computeLayout(initial).total}
      defaultProps={initial}
      calculateMetadata={({props}) => ({
        durationInFrames: computeLayout(props as NewsShortProps).total,
      })}
    />
    <DirectedRoot />
    <Composition
      id="JobShort"
      component={JobShort}
      width={WIDTH}
      height={HEIGHT}
      fps={FPS}
      durationInFrames={960}
      defaultProps={jobDefaults}
      calculateMetadata={({props}) => ({durationInFrames: Math.max(1, (props as JobProps).totalFrames || 960)})}
    />
  </>
);
