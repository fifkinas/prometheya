import { useEffect, useRef, useState } from 'react';
import { CalendarDays, ChevronDown, ChevronLeft, ChevronRight } from 'lucide-react';

import { Button, DateField } from '@/components/ui';
import { useMotionAllowed } from '@/hooks/useMotionAllowed';

import { dayWords, dayWordsShort, shiftDay, usePanelDay } from './panelDay';

interface PanelDayControlProps {
    /** «16:25» — drawn after the day while the panel is on today. */
    time?: string | undefined;
    /** The phone's row under the person page's back link: the long form always. */
    row?: boolean;
}

const STEP =
    'inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-md border border-line text-ink transition-colors duration-100 hover:bg-surface-hover disabled:cursor-not-allowed disabled:opacity-40';

/**
 * The panel's day as a control («Р-27m», P-156 D3).
 *
 * On today the bar reads as it always did — the day, then the clock — and the
 * day is a button. It opens a small panel in the bar's own menu pattern
 * (outside press and Escape close it): ‹ the day before, the date field up to
 * today, › the day after (shut on today), «Сьогодні». On another day the
 * button reads that day, the clock gives way to the words «не сьогодні» on the
 * warning tokens (never the colour alone), and «Сьогодні» stands in the bar
 * itself, one press back. Between 768 and 1023 px the day is the short
 * «пн, 16.11», where the bar used to drop it — up to 1279 px on a chosen day.
 */
export default function PanelDayControl({ time, row = false }: PanelDayControlProps) {
    const { day, today, isToday, setDay } = usePanelDay();
    const [open, setOpen] = useState(false);
    const boxRef = useRef<HTMLDivElement>(null);
    const menuMotion = useMotionAllowed() ? 'menu-in' : '';
    const words = dayWords(day, today);

    useEffect(() => {
        if (!open) return;
        const onDown = (event: PointerEvent) => {
            if (!boxRef.current?.contains(event.target as Node)) setOpen(false);
        };
        const onKey = (event: KeyboardEvent) => {
            if (event.key === 'Escape') setOpen(false);
        };
        document.addEventListener('pointerdown', onDown);
        document.addEventListener('keydown', onKey);
        return () => {
            document.removeEventListener('pointerdown', onDown);
            document.removeEventListener('keydown', onKey);
        };
    }, [open]);

    return (
        <div
            data-testid="panel-day"
            // In the bar the control keeps its width and the viewer's name gives
            // way (it truncates); a shrunk control drew the day over «не сьогодні».
            className={`flex items-center gap-2 ${row ? 'min-w-0 flex-wrap' : 'shrink-0'}`}
        >
            <div ref={boxRef} className={row ? 'relative min-w-0' : 'relative shrink-0'}>
                <button
                    type="button"
                    aria-haspopup="dialog"
                    aria-expanded={open}
                    aria-label={`День панелі: ${words}. Змінити`}
                    onClick={() => setOpen((was) => !was)}
                    className="tnum flex min-h-11 min-w-0 items-center gap-1.5 rounded-md px-2 text-sm whitespace-nowrap text-ink-subtle transition-colors duration-100 hover:bg-surface-hover hover:text-ink"
                >
                    <CalendarDays size={16} aria-hidden="true" className="shrink-0" />
                    {row ? (
                        <span className={isToday ? '' : 'font-semibold text-ink'}>{words}</span>
                    ) : (
                        // On a chosen day «не сьогодні» and «Сьогодні» take the
                        // room, so the long form waits for 1280 px (measured at 1024
                        // beside the sidebar: the bar overflowed by 117 px).
                        <>
                            <span
                                className={
                                    isToday ? 'lg:hidden' : 'font-semibold text-ink xl:hidden'
                                }
                            >
                                {dayWordsShort(day)}
                            </span>
                            <span
                                className={
                                    isToday
                                        ? 'hidden lg:inline'
                                        : 'hidden font-semibold text-ink xl:inline'
                                }
                            >
                                {words}
                            </span>
                        </>
                    )}
                    <ChevronDown size={14} aria-hidden="true" className="shrink-0" />
                </button>
                {open && (
                    <div
                        role="dialog"
                        aria-label="День, за який показано дані"
                        className={`absolute left-0 z-20 mt-1 flex w-[min(300px,calc(100vw-32px))] origin-top-left flex-col gap-2 rounded-md border border-line bg-surface p-2 shadow-3 ${menuMotion}`}
                    >
                        <div className="flex items-center gap-2">
                            <button
                                type="button"
                                className={STEP}
                                aria-label="Попередній день"
                                title="Попередній день"
                                onClick={() => setDay(shiftDay(day, -1))}
                            >
                                <ChevronLeft size={18} aria-hidden="true" />
                            </button>
                            <div className="min-w-0 flex-1">
                                <DateField
                                    inputSize="sm"
                                    value={day}
                                    max={today}
                                    aria-label="День, за який показано дані"
                                    onChange={(picked) => {
                                        // A typed day after today is no day to show; the
                                        // field draws the shown day back.
                                        if (picked && picked <= today) setDay(picked);
                                    }}
                                />
                            </div>
                            <button
                                type="button"
                                className={STEP}
                                aria-label="Наступний день"
                                title={isToday ? 'Наступний день ще не настав' : 'Наступний день'}
                                disabled={isToday}
                                onClick={() => setDay(shiftDay(day, 1))}
                            >
                                <ChevronRight size={18} aria-hidden="true" />
                            </button>
                        </div>
                        <Button
                            variant="secondary"
                            size="md"
                            disabled={isToday}
                            onClick={() => {
                                setDay(today);
                                setOpen(false);
                            }}
                        >
                            Сьогодні
                        </Button>
                    </div>
                )}
            </div>
            {isToday ? (
                time && (
                    <time className="tnum shrink-0 text-sm whitespace-nowrap text-ink-subtle">
                        {time}
                    </time>
                )
            ) : (
                <>
                    <span className="shrink-0 rounded-sm border border-warning/40 bg-warning/15 px-1.5 py-0.5 text-xs font-semibold whitespace-nowrap text-ink">
                        не сьогодні
                    </span>
                    <Button
                        variant="ghost"
                        size="sm"
                        className="shrink-0"
                        onClick={() => setDay(today)}
                    >
                        Сьогодні
                    </Button>
                </>
            )}
        </div>
    );
}
