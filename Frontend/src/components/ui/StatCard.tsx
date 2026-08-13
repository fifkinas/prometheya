import type { ReactNode } from 'react';

import { Card } from './Card';
import { useCountUp } from '@/hooks/useCountUp';

export interface StatCardProps {
    label: string; // sentence case; .overline uppercases
    value: number | string; // numbers animate; strings render as-is
    hint?: string;
    live?: boolean;
    tone?: 'default' | 'success' | 'danger';
    icon?: ReactNode; // 16px lucide, optional
}

const toneClass = {
    default: 'text-ink',
    success: 'text-success',
    danger: 'text-danger',
} as const;

export function StatCard({
    label,
    value,
    hint,
    live = false,
    tone = 'default',
    icon,
}: StatCardProps) {
    const numeric = typeof value === 'number';
    const animated = useCountUp(numeric ? value : 0);

    return (
        <Card padding="md" className="flex flex-col gap-1">
            <div className="flex items-center justify-between gap-2">
                <span className="overline">{label}</span>
                {live && (
                    <span
                        aria-hidden="true"
                        className="h-1.5 w-1.5 animate-pulse rounded-full bg-success"
                    />
                )}
                {icon}
            </div>
            <span className={`text-3xl font-semibold tracking-tight tnum ${toneClass[tone]}`}>
                {numeric ? animated.toLocaleString('uk-UA') : value}
            </span>
            {hint && <span className="text-sm text-ink-muted">{hint}</span>}
        </Card>
    );
}
