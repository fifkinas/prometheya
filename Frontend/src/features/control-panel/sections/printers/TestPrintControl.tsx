import { useState } from 'react';

import type { TestPrintMode } from '@/api/staff.api';
import { Button, Select } from '@/components/ui';

/**
 * «Тестовий друк» with the choice of what it prints («З-0», 05.10.2026).
 *
 * The printer day asks one question per machine — does it draw the unit QR
 * natively or only as a bitmap — and the route has answered it since
 * 11.09.2026 (`POST /admin/printers/{code}/test?unit_qr_mode=`); what was
 * missing is a way to ask without DevTools. The plain test stays the default,
 * so a press that nobody thought about prints what it always printed.
 *
 * «Лінійка шрифтів» («Ж-1f», 30.10.2026) is offered only on the two battery
 * rolls (58 × 40, 65 × 20) — the server refuses it elsewhere — and only where
 * the caller knows the roll (`roll`). Since «Ж-1g» nothing waits on it: the
 * card's narrower face is fitted by an upper bound, and the ruler only shows
 * how each face looks on that roll.
 */

type Choice = '' | TestPrintMode;

const RULER_ROLLS: [number, number][] = [
    [58, 40],
    [65, 20],
];

const OPTIONS: { value: Choice; label: string }[] = [
    { value: '', label: 'Звичайний тест - текст і растр' },
    { value: 'native', label: 'QR виробу текстом - 3 етикетки' },
    { value: 'bitmap', label: 'QR виробу растром - 1 етикетка' },
    { value: 'picture', label: 'Наклейка малюнком - 1 етикетка' },
];

const RULER_OPTION: { value: Choice; label: string } = {
    value: 'ruler',
    label: 'Лінійка шрифтів - 1 етикетка',
};

const HINT: Record<TestPrintMode, string> = {
    ruler: 'Одна етикетка: цифри й літери шрифтами B, C і D - як кожен шрифт виглядає на цьому рулоні.',
    native: 'Три етикетки з серійним 0000000000 - режими 1, 3 і 5 по черзі. Такого виробу немає, у базу нічого не пишеться. Скануйте сканером столу, не телефоном.',
    bitmap: 'Одна етикетка «Тест QR: РАСТР» з серійним 0000000000. Такого виробу немає, у базу нічого не пишеться. Скануйте сканером столу, не телефоном.',
    picture:
        'Одна наклейка, намальована сервером, - так друкуватиме «Вид наклейок: Малюнок». Подивіться, чи поля з усіх боків однакові й чи нічого не обрізано. Суцільно чорна - увімкніть «Інвертувати малюнок».',
};

export default function TestPrintControl({
    testing,
    onTest,
    variant = 'secondary',
    roll,
}: {
    testing: boolean;
    onTest: (mode: TestPrintMode | undefined) => void;
    variant?: 'secondary' | 'outline';
    /** The card's roll, millimetres; the ruler is offered on the battery rolls only. */
    roll?: { width_mm: number; height_mm: number };
}) {
    const [choice, setChoice] = useState<Choice>('');
    const rulerFits =
        roll !== undefined &&
        RULER_ROLLS.some(([w, h]) => w === roll.width_mm && h === roll.height_mm);
    const options = rulerFits ? [...OPTIONS, RULER_OPTION] : OPTIONS;

    return (
        <div className="flex flex-col gap-2">
            <div className="flex flex-wrap items-end gap-2">
                <div className="w-72 max-w-full">
                    <Select
                        label="Що надрукує тест"
                        selectSize="sm"
                        value={choice}
                        options={options}
                        onChange={(e) => setChoice(e.target.value as Choice)}
                    />
                </div>
                <Button
                    variant={variant}
                    size="sm"
                    isLoading={testing}
                    onClick={() => onTest(choice === '' ? undefined : choice)}
                >
                    Тестовий друк
                </Button>
            </div>
            {choice !== '' && (
                <p className="m-0 max-w-prose text-xs text-ink-subtle">{HINT[choice]}</p>
            )}
        </div>
    );
}
