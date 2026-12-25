import { Composition, registerRoot } from "remotion";
import type { FC } from "react";
import { ReelComposition, type ReelProps } from "./ReelComposition";

const defaultProps: ReelProps = {
  baseVideoPath: "",
  words: [],
  brandTheme: "the_pod_studio",
  captionPreset: "editorial_mixed",
  hookText: "",
  logoPath: "",
  showWaveform: false,
  durationInFrames: 900,
  fps: 30,
  width: 1080,
  height: 1920,
};

const RemotionRoot: FC = () => <Composition
  id="ReelOverlay"
  component={ReelComposition}
  defaultProps={defaultProps}
  durationInFrames={defaultProps.durationInFrames}
  fps={defaultProps.fps}
  width={defaultProps.width}
  height={defaultProps.height}
  calculateMetadata={({ props }: { props: ReelProps }) => ({
    durationInFrames: props.durationInFrames,
    fps: props.fps,
    width: props.width,
    height: props.height,
  })}
/>;

registerRoot(RemotionRoot);
