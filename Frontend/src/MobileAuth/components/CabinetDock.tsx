import { useRef, type KeyboardEvent } from 'react';
import { CalendarDays, House, Printer, UserRound, type LucideIcon } from 'lucide-react';

export type CabinetScreen = 'today' | 'print' | 'days' | 'profile';

/** One screen of a dock: its id (the `tab-{id}` / `panel-{id}` pair), its word, its icon. */
export interface DockScreen<T extends string> {
    id: T;
    label: string;
    icon: LucideIcon;
}

const CABINET_SCREENS: DockScreen<CabinetScreen>[] = [
    { id: 'today', label: 'Сьогодні', icon: House },
    { id: 'print', label: 'Друк', icon: Printer },
    { id: 'days', label: 'Табель', icon: CalendarDays },
    { id: 'profile', label: 'Профіль', icon: UserRound },
];

interface CabinetDockProps<T extends string> {
    active: T;
    onChange: (screen: T) => void;
    /**
     * The screens, when they are not the floor cabinet's four — the home
     * cabinet («СК-45») has three. Three or four: the dock is that many equal
     * columns.
     */
    screens?: DockScreen<T>[];
}

/**
 * The phone cabinet's four screens under the thumb («Р-27» pass 2, S3b).
 *
 * The `Tabs` primitive's semantics — a named tablist, `tab-{id}` controlling
 * `panel-{id}` (the ids `TabPanel` draws), arrow keys, Home and End — styled as
 * the approved dock: four equal columns, a 22 px icon in a 60×32 pill that
 * takes the accent tint when its screen is open, the label under it. Glass,
 * because the screen scrolls under it; the pill's tint fades in over
 * `--dur-2` and not at all under reduced motion.
 */
export function CabinetDock<T extends string = CabinetScreen>({
    active,
    onChange,
    screens,
}: CabinetDockProps<T>) {
    const listRef = useRef<HTMLDivElement>(null);
    const items = screens ?? (CABINET_SCREENS as unknown as DockScreen<T>[]);

    const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
        const index = items.findIndex((s) => s.id === active);
        const last = items.length - 1;
        let next = -1;
        if (event.key === 'ArrowRight') next = index === last ? 0 : index + 1;
        else if (event.key === 'ArrowLeft') next = index === 0 ? last : index - 1;
        else if (event.key === 'Home') next = 0;
        else if (event.key === 'End') next = last;
        const target = items[next];
        if (!target) return;
        event.preventDefault();
        onChange(target.id);
        listRef.current?.querySelector<HTMLButtonElement>(`#tab-${target.id}`)?.focus();
    };

    return (
        <nav
            aria-label="Розділи кабінету"
            data-dock
            className="fixed inset-x-0 bottom-0 z-30 border-t border-glass-line bg-glass pb-[calc(10px+env(safe-area-inset-bottom))] shadow-3 backdrop-blur-[14px] backdrop-saturate-[1.15]"
        >
            {/* Focus lives on the active tab (roving tabindex), as in the `Tabs` primitive. */}
            {/* eslint-disable-next-line jsx-a11y/interactive-supports-focus */}
            <div
                ref={listRef}
                role="tablist"
                aria-label="Розділи кабінету"
                onKeyDown={onKeyDown}
                className={`mx-auto grid max-w-3xl px-1.5 pt-1.5 ${
                    items.length === 3 ? 'grid-cols-3' : 'grid-cols-4'
                }`}
            >
                {items.map(({ id, label, icon: Icon }) => {
                    const selected = id === active;
                    return (
                        <button
                            key={id}
                            type="button"
                            role="tab"
                            id={`tab-${id}`}
                            aria-selected={selected}
                            aria-controls={`panel-${id}`}
                            tabIndex={selected ? 0 : -1}
                            onClick={() => onChange(id)}
                            className={`flex min-h-14 min-w-0 flex-col items-center justify-center gap-1 rounded-md text-[11.5px] font-semibold focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent ${
                                selected ? 'text-ink' : 'text-ink-subtle'
                            }`}
                        >
                            <span className="relative grid h-8 min-w-[60px] place-items-center rounded-full">
                                <span
                                    aria-hidden="true"
                                    className={`absolute inset-0 rounded-full bg-accent/[0.18] motion-safe:transition-opacity motion-safe:duration-[var(--dur-2)] motion-safe:ease-swift ${
                                        selected ? 'opacity-100' : 'opacity-0'
                                    }`}
                                />
                                <Icon
                                    size={22}
                                    aria-hidden="true"
                                    className={`relative ${selected ? 'text-accent-text' : ''}`}
                                />
                            </span>
                            {label}
                        </button>
                    );
                })}
            </div>
        </nav>
    );
}
