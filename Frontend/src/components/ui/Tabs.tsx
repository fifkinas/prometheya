import React, { useRef } from 'react';

export interface TabItem {
    id: string;
    label: React.ReactNode;
    badge?: React.ReactNode;
}

export interface TabsProps {
    tabs: TabItem[];
    active: string;
    onChange: (id: string) => void;
    className?: string;
}

/**
 * Tabs with keyboard navigation.
 *
 * Left/right arrows switch, Home/End jump to either end -- exactly how tabs
 * behave under the WAI-ARIA specification. Tabs on every screen used to be
 * just a row of <div>s with onClick: no focus, no keyboard, nothing announced.
 *
 */
export const Tabs: React.FC<TabsProps> = ({ tabs, active, onChange, className = '' }) => {
    const refs = useRef<Record<string, HTMLButtonElement | null>>({});

    const handleKeyDown = (e: React.KeyboardEvent) => {
        const index = tabs.findIndex((t) => t.id === active);
        if (index === -1) return;

        let next = index;
        if (e.key === 'ArrowRight') next = (index + 1) % tabs.length;
        else if (e.key === 'ArrowLeft') next = (index - 1 + tabs.length) % tabs.length;
        else if (e.key === 'Home') next = 0;
        else if (e.key === 'End') next = tabs.length - 1;
        else return;

        e.preventDefault();
        const tab = tabs[next];
        if (!tab) return;
        onChange(tab.id);
        refs.current[tab.id]?.focus();
    };

    return (
        // The tablist itself does not take focus -- and must not, under the ARIA APG
        // pattern: focus lives on the active tab (roving tabindex below), and keydown
        // bubbles up here from it. The rule does not know about this case.
        // eslint-disable-next-line jsx-a11y/interactive-supports-focus
        <div
            role="tablist"
            onKeyDown={handleKeyDown}
            className={`flex gap-1 overflow-x-auto rounded-2xl border border-line bg-surface p-1 ${className}`}
        >
            {tabs.map((tab) => {
                const selected = tab.id === active;
                return (
                    <button
                        key={tab.id}
                        ref={(el) => {
                            refs.current[tab.id] = el;
                        }}
                        role="tab"
                        type="button"
                        id={`tab-${tab.id}`}
                        aria-selected={selected}
                        aria-controls={`panel-${tab.id}`}
                        // Only the active tab is reachable by Tab; the rest by arrow keys.
                        tabIndex={selected ? 0 : -1}
                        onClick={() => onChange(tab.id)}
                        className={[
                            'flex shrink-0 items-center gap-2 rounded-xl px-4 py-2.5 text-sm font-bold whitespace-nowrap transition-colors',
                            selected
                                ? 'bg-accent text-on-accent'
                                : 'text-ink-muted hover:bg-surface-hover hover:text-ink',
                        ].join(' ')}
                    >
                        {tab.label}
                        {tab.badge}
                    </button>
                );
            })}
        </div>
    );
};

export const TabPanel: React.FC<{ id: string; active: string; children: React.ReactNode }> = ({
    id,
    active,
    children,
}) =>
    id === active ? (
        <div role="tabpanel" id={`panel-${id}`} aria-labelledby={`tab-${id}`} tabIndex={0}>
            {children}
        </div>
    ) : null;
