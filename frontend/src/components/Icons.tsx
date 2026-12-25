import {
  Activity,
  Award,
  BarChart3,
  ChevronDown,
  ChevronRight,
  ChevronUp,
  Eye,
  EyeOff,
  ListChecks,
  MessageSquare,
  Moon,
  Radio,
  Sparkles,
  Sun,
  Table2,
  Target,
  Trophy,
  User,
  X,
} from 'lucide-react';

interface IconProps {
  className?: string;
}

export function IconLive({ className = 'h-4 w-4' }: IconProps) {
  return <Radio className={className} aria-hidden="true" />;
}

export function IconOverview({ className = 'h-4 w-4' }: IconProps) {
  return <Activity className={className} aria-hidden="true" />;
}

export function IconScorecard({ className = 'h-4 w-4' }: IconProps) {
  return <Table2 className={className} aria-hidden="true" />;
}

export function IconCommentary({ className = 'h-4 w-4' }: IconProps) {
  return <ListChecks className={className} aria-hidden="true" />;
}

export function IconStats({ className = 'h-4 w-4' }: IconProps) {
  return <BarChart3 className={className} aria-hidden="true" />;
}

export function IconPredict({ className = 'h-4 w-4' }: IconProps) {
  return <Target className={className} aria-hidden="true" />;
}

export function IconChat({ className = 'h-4 w-4' }: IconProps) {
  return <MessageSquare className={className} aria-hidden="true" />;
}

export function IconAsk({ className = 'h-4 w-4' }: IconProps) {
  return <Sparkles className={className} aria-hidden="true" />;
}

export function IconTrophy({ className = 'h-4 w-4' }: IconProps) {
  return <Trophy className={className} aria-hidden="true" />;
}

export function IconAward({ className = 'h-4 w-4' }: IconProps) {
  return <Award className={className} aria-hidden="true" />;
}

export function IconUser({ className = 'h-4 w-4' }: IconProps) {
  return <User className={className} aria-hidden="true" />;
}

export function IconClose({ className = 'h-4 w-4' }: IconProps) {
  return <X className={className} aria-hidden="true" />;
}

export function IconEye({
  off = false,
  className = 'h-4 w-4',
}: {
  off?: boolean;
  className?: string;
}) {
  return off ? (
    <EyeOff className={className} aria-hidden="true" />
  ) : (
    <Eye className={className} aria-hidden="true" />
  );
}

export function IconChevron({ className = 'h-3.5 w-3.5' }: IconProps) {
  return <ChevronDown className={className} aria-hidden="true" />;
}

export function IconChevronUp({ className = 'h-3.5 w-3.5' }: IconProps) {
  return <ChevronUp className={className} aria-hidden="true" />;
}

export function IconChevronRight({ className = 'h-3.5 w-3.5' }: IconProps) {
  return <ChevronRight className={className} aria-hidden="true" />;
}

export function IconSun({ className = 'h-4 w-4' }: IconProps) {
  return <Sun className={className} aria-hidden="true" />;
}

export function IconMoon({ className = 'h-4 w-4' }: IconProps) {
  return <Moon className={className} aria-hidden="true" />;
}
