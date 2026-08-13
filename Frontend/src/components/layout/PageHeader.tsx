import type { ReactNode } from 'react';

export default function PageHeader({ title, actions }: { title: string; actions?: ReactNode }) {
    return (
        <div className="mb-4 flex items-center justify-between gap-3">
            <h1 className="truncate text-xl font-semibold tracking-tight text-ink">{title}</h1>
            <div className="flex shrink-0 items-center gap-2">{actions}</div>
        </div>
    );
}
