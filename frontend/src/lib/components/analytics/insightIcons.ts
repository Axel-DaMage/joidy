import { Activity, Archive, Award, Briefcase, Calendar, CalendarCheck, CircleCheck, Clock, CloudRain, Database, Flame, Focus, GitCommitHorizontal, GitPullRequest, GitMerge, CodeXml, Heart, Lightbulb, Medal, Minus, PartyPopper, Pencil, ChartPie, Shuffle, Smile, Sparkles, Sprout, Sun, Target, ThumbsUp, Trophy, TrendingDown, TrendingUp, Zap } from '$lib/icons';

/**
 * Icons the insight rules can emit (lib/utils/insights.ts), imported
 * statically so they paint with the first frame. `DynamicIcon` would fall
 * back to a blank circle while it lazy-loads the full lucide set for any name
 * outside its curated map.
 */
type IconComponent = typeof Activity;

export const INSIGHT_ICONS: Record<string, IconComponent> = {
  activity: Activity,
  archive: Archive,
  award: Award,
  briefcase: Briefcase,
  calendar: Calendar,
  'calendar-check': CalendarCheck,
  'circle-check': CircleCheck,
  clock: Clock,
  'cloud-rain': CloudRain,
  database: Database,
  flame: Flame,
  focus: Focus,
  'git-commit-horizontal': GitCommitHorizontal,
  'git-pull-request': GitPullRequest,
  'git-merge': GitMerge,
  'code-xml': CodeXml,
  heart: Heart,
  lightbulb: Lightbulb,
  medal: Medal,
  minus: Minus,
  'party-popper': PartyPopper,
  pencil: Pencil,
  'pie-chart': ChartPie,
  shuffle: Shuffle,
  smile: Smile,
  sparkles: Sparkles,
  sprout: Sprout,
  sun: Sun,
  target: Target,
  'thumbs-up': ThumbsUp,
  trophy: Trophy,
  'trending-down': TrendingDown,
  'trending-up': TrendingUp,
  zap: Zap,
};

export const insightIcon = (name: string): IconComponent =>
  INSIGHT_ICONS[name] ?? Sparkles;
