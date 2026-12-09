/** Props accepted by the reactive icon wrappers in `$lib/icons`. */
export interface IconProps {
  size?: number | string;
  color?: string;
  strokeWidth?: number | string;
  absoluteStrokeWidth?: boolean;
  class?: string;
  style?: string;
  [key: string]: unknown;
}
