import { useState } from 'react';
import { Printer } from 'lucide-react';

import { Button, Card, Input, Select } from '@/components/ui';
import type { PrintRole } from '@/api/staff.api';
import PrintTargetList from '@/features/staff/PrintTargetList';
import { ROLES, clampAmount, printRoleOf, roleHint } from '@/features/staff/printTargets';
import { useWorkersQuery } from '@/features/foreman/api/foremanQueries';
import type { PrintForTarget } from '@/MobileAuth/hooks/useMobilePrint';

export interface PrintForOthers {
    /** Whose roster to ask for — the reader's own payroll number. */
    foremanCode: string;
    /** A run is already on its way; paper is irreversible, so the button waits. */
    isPrinting: boolean;
    onPrint: (job: PrintForTarget) => void;
}

/**
 * «Друк за працівника» — the senior's own people, from his own phone («Л-1»).
 *
 * Before this, a senior welder who wanted a roll of labels for one of his
 * welders had two ways and neither was his: ask the foreman, or walk to the
 * tablet. The cabinet's «Друк» tab printed for the holder of the phone and
 * nobody else (`targetWorkerCode` was the literal null), so labels for a
 * welder were routinely run off the senior's own number — and then the two
 * men's output was wrong for the month, which is what pay is counted on.
 *
 * Mounted only when `GET /foreman/check-session` answers `print_for` other
 * than «nobody», so a line worker's cabinet asks the roster route nothing.
 * The server decides that once, from `foreman_service.reach_of` — the same
 * rule the print route itself reads, so a name on this list cannot be a name
 * the printer then refuses.
 *
 * Everything is answered before the dialog opens: the person, the sticker and
 * the run. That is what makes it three taps — «Друк», a face, «Друкувати» —
 * and it is why the dialog opens straight at «Друк» instead of asking
 * «Хто ви сьогодні?» about a man who is not holding the phone.
 */
export function CabinetPrintTargets({ foremanCode, isPrinting, onPrint }: PrintForOthers) {
    const workersQuery = useWorkersQuery(foremanCode);

    const [targetCode, setTargetCode] = useState('');
    const [role, setRole] = useState<PrintRole>('solderer');
    const [amount, setAmount] = useState('1');
    const [startFrom, setStartFrom] = useState('1');
    // Collapsed by default: a run starts at 1 on almost every shift, and a
    // field nobody touches is a field in the way of the button below it.
    const [startOpen, setStartOpen] = useState(false);
    const [targetError, setTargetError] = useState<string | null>(null);

    const picked = targetCode
        ? workersQuery.data?.find((w) => w.unique_code === targetCode)
        : undefined;
    const hintedRole = printRoleOf(picked);

    const submit = () => {
        if (!picked) {
            setTargetError('Оберіть працівника');
            return;
        }
        setTargetError(null);
        onPrint({
            targetWorkerCode: picked.unique_code,
            targetName: picked.full_name,
            printRole: role,
            amount: clampAmount(amount),
            startFrom: clampAmount(startFrom),
        });
    };

    return (
        <Card padding="md">
            <section className="flex w-full min-w-0 flex-col gap-4" aria-label="Друк за працівника">
                <div>
                    <h3 className="m-0 text-base font-semibold text-ink">Друк за працівника</h3>
                    {/* Said out loud because it is the whole point of the
                        screen, and because the opposite is what used to
                        happen by accident. */}
                    <p className="mt-1 text-sm text-ink-muted">
                        Етикетки підуть на його номер і в його виробіток, не у ваш.
                    </p>
                </div>

                <PrintTargetList
                    workers={workersQuery.data}
                    loadError={workersQuery.error ?? null}
                    onRetry={() => void workersQuery.refetch()}
                    selectedCode={targetCode}
                    onSelect={(code) => {
                        setTargetCode(code);
                        setTargetError(null);
                        // Re-read on every pick: tapping through three welders
                        // must not carry the second man's hand-changed role
                        // onto the third.
                        const hinted = printRoleOf(
                            workersQuery.data?.find((w) => w.unique_code === code),
                        );
                        if (hinted) setRole(hinted);
                    }}
                    error={targetError}
                />

                <Select
                    label="Роль"
                    value={role}
                    onChange={(e) => setRole(e.target.value as PrintRole)}
                    options={ROLES}
                    hint={roleHint(hintedRole, !!picked)}
                />

                <Input
                    label="Кількість"
                    type="tel"
                    inputMode="numeric"
                    value={amount}
                    onChange={(e) => setAmount(e.target.value.replace(/\D/g, ''))}
                    onBlur={() => setAmount(String(clampAmount(amount)))}
                    hint="1–1000"
                />

                {startOpen ? (
                    <Input
                        label="Почати з номера"
                        type="tel"
                        inputMode="numeric"
                        value={startFrom}
                        onChange={(e) => setStartFrom(e.target.value.replace(/\D/g, ''))}
                        onBlur={() => setStartFrom(String(clampAmount(startFrom)))}
                        hint="Наскрізна нумерація етикеток"
                    />
                ) : (
                    <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => setStartOpen(true)}
                    >
                        Інший початковий номер
                    </Button>
                )}

                <Button type="button" size="lg" disabled={isPrinting} onClick={submit}>
                    <Printer size={18} aria-hidden="true" />
                    {isPrinting ? 'Друкуємо…' : 'Друкувати'}
                </Button>
            </section>
        </Card>
    );
}
