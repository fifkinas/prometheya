import { useState } from 'react';

import type { UnitQrMode } from '@/api/staff.api';
import { Button, Select } from '@/components/ui';

/**
 * «Тестовий друк» with the choice of what it prints («З-0», 05.10.2026).
 *
 * The printer day asks one question per machine — does it draw the unit QR
 * natively or only as a bitmap — and the route has answered it since
 * 11.09.2026 (`POST /admin/printers/{code}/test?unit_qr_mode=`); what was
 * missing is a way to ask without DevTools. The plain test stays the default,
 * so a press that nobody thought about prints what it always printed.
 */

type Choice = '' | UnitQrMode;

const OPTIONS: { value: Choice; label: string }[] = [
    { value: '', label: 'Звичайний тест — текст і растр' },
    { value: 'native', label: 'QR виробу текстом — 3 етикетки' },
    { value: 'bitmap', label: 'QR виробу растром — 1 етикетка' },
];

const HINT: Record<UnitQrMode, string> = {
    native: 'Три етикетки з серійним 0000000000 — режими 1, 3 і 5 по черзі. Такого виробу немає, у базу нічого не пишеться. Скануйте сканером столу, не телефоном.',
    bitmap: 'Одна етикетка «Тест QR: РАСТР» з серійним 0000000000. Такого виробу немає, у базу нічого не пишеться. Скануйте сканером столу, не телефоном.',
};

export default function TestPrintControl({
    testing,
    onTest,
    variant = 'secondary',
}: {
    testing: boolean;
    onTest: (mode: UnitQrMode | undefined) => void;
    variant?: 'secondary' | 'outline';
}) {
    const [choice, setChoice] = useState<Choice>('');

    return (
        <div className="flex flex-col gap-2">
            <div className="flex flex-wrap items-end gap-2">
                <div className="w-72 max-w-full">
                    <Select
                        label="Що надрукує тест"
                        selectSize="sm"
                        value={choice}
                        options={OPTIONS}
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
