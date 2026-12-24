import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Printer } from 'lucide-react';

import { Button, Card, Input, Select, useConfirm } from '@/components/ui';
import { adminApi } from '@/api/admin.api';
import { staffApi } from '@/api/staff.api';
import type { AssignablePost } from '@/api/foreman.api';
import { foremanKeys } from '@/api/queryKeys';
import type { PrintRole } from '@/api/staff.api';
import { getRoleLabel } from '@/lib/roles';
import PrintTargetList from '@/features/staff/PrintTargetList';
import { ROLES, clampAmount, printRoleOf, roleHint } from '@/features/staff/printTargets';
import { useWorkersQuery } from '@/features/foreman/api/foremanQueries';
import { stationErrorText } from '@/features/stations/stationErrors';
import type { PrintForTarget } from '@/MobileAuth/hooks/useMobilePrint';
import type { WorkerInfo } from '@/types';

export interface PrintForOthers {
    /** Whose roster to ask for — the reader's own payroll number. */
    foremanCode: string;
    /**
     * The posts this reader may put on one of these cards, from check-session
     * («Р-15»). Empty for everybody else, and then the control is not drawn: a
     * dropdown with nothing in it can only refuse.
     */
    assignablePosts: AssignablePost[];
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
export function CabinetPrintTargets({
    foremanCode,
    assignablePosts,
    isPrinting,
    onPrint,
}: PrintForOthers) {
    const workersQuery = useWorkersQuery(foremanCode);
    const queryClient = useQueryClient();
    const confirm = useConfirm();

    const [targetCode, setTargetCode] = useState('');
    const [role, setRole] = useState<PrintRole>('solderer');
    const [amount, setAmount] = useState('1');
    const [startFrom, setStartFrom] = useState('1');
    // Collapsed by default: a run starts at 1 on almost every shift, and a
    // field nobody touches is a field in the way of the button below it.
    const [startOpen, setStartOpen] = useState(false);
    const [targetError, setTargetError] = useState<string | null>(null);
    // The post shown in the «Посада» field. Its own state rather than a read of
    // the picked row, because the field has to hold what was just chosen while
    // the roster refetches — a control that snapped back to the old post for
    // half a second would read as a save that did not happen.
    const [postCode, setPostCode] = useState('');
    const [postNotice, setPostNotice] = useState<string | null>(null);

    const picked = targetCode
        ? workersQuery.data?.find((w) => w.unique_code === targetCode)
        : undefined;
    const hintedRole = printRoleOf(picked);
    const mayAssignPosts = assignablePosts.length > 0;
    const pickedPost = picked?.specialization ?? '';

    // The badge's outcome stays under its button until the next pick: a
    // sticker came out of a printer somewhere, and the person holding the
    // phone has to know which one to walk to.
    const badgeMutation = useMutation({
        networkMode: 'always',
        mutationFn: ({ id }: { id: number; name: string }) => staffApi.printBadge(id),
    });

    const postMutation = useMutation({
        mutationFn: ({ id, code }: { id: number; code: string; name: string; label: string }) =>
            adminApi.updateWorkerProfile(id, { specialization: code }),
        onSuccess: (_res, { name, label }) => {
            setPostNotice(`${name} - тепер «${label}».`);
            // The roster is what the next person to open this screen reads,
            // and the post travels on it.
            void queryClient.invalidateQueries({ queryKey: foremanKeys.workers() });
        },
    });

    /**
     * Follow the pick.
     *
     * The field shows this person's post when it is one of the caller's to
     * assign, and nothing when it is not — a trainee's post is on the senior's
     * roster and is not his to hand out, so showing it selected would offer to
     * «save» a post the route refuses.
     */
    const followPick = (row: WorkerInfo | undefined) => {
        const post = row?.specialization ?? '';
        setPostCode(assignablePosts.some((p) => p.code === post) ? post : '');
        setPostNotice(null);
        postMutation.reset();
        badgeMutation.reset();
    };

    const choosePost = (code: string) => {
        setPostNotice(null);
        postMutation.reset();
        setPostCode(code);
        if (!picked || !code || code === pickedPost) return;
        postMutation.mutate({
            id: picked.id,
            code,
            name: picked.full_name,
            label: assignablePosts.find((p) => p.code === code)?.label_uk ?? code,
        });
    };

    /**
     * «Надрукувати бейдж» — asks first, because what it ends cannot be had
     * back: the badge the person carries stops working the moment the new one
     * prints, and the phone does not know whether they carry one.
     */
    const printBadge = async () => {
        if (!picked) {
            setTargetError('Оберіть працівника');
            return;
        }
        const ok = await confirm({
            title: `Надрукувати бейдж для ${picked.full_name}?`,
            message:
                'Наклейка з QR вийде з принтера наклейок для людей. Бейдж, який ця людина має зараз, перестане діяти, щойно новий надрукується.',
            confirmLabel: 'Надрукувати бейдж',
        });
        if (ok) badgeMutation.mutate({ id: picked.id, name: picked.full_name });
    };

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
                        const row = workersQuery.data?.find((w) => w.unique_code === code);
                        const hinted = printRoleOf(row);
                        if (hinted) setRole(hinted);
                        followPick(row);
                    }}
                    error={targetError}
                />

                {mayAssignPosts && (
                    <div className="flex flex-col gap-1">
                        <Select
                            label="Посада"
                            value={postCode}
                            disabled={!picked || postMutation.isPending}
                            onChange={(e) => choosePost(e.target.value)}
                            options={assignablePosts.map((p) => ({
                                value: p.code,
                                label: p.label_uk,
                            }))}
                            placeholder={
                                picked
                                    ? `Зараз - «${getRoleLabel(pickedPost)}»`
                                    : 'Спершу оберіть працівника'
                            }
                            hint="Ви призначаєте лише посади своєї ділянки. Решту картки редагує бригадир або відділ кадрів."
                            error={postMutation.isError ? postMutation.error.message : undefined}
                        />
                        {/* Always mounted, the sentence inside it conditional:
                            a live region inserted in the same commit as its
                            text is routinely not announced. Empty, it is a
                            flex item of no height. */}
                        <p aria-live="polite" className="m-0 pl-1 text-sm text-ink">
                            {postMutation.isPending ? 'Зберігаємо…' : (postNotice ?? '')}
                        </p>
                    </div>
                )}

                <Select
                    label="Роль"
                    value={role}
                    onChange={(e) => setRole(e.target.value as PrintRole)}
                    options={ROLES}
                    hint={roleHint(hintedRole, !!picked, mayAssignPosts)}
                />

                <Input
                    label="Кількість"
                    type="tel"
                    inputMode="numeric"
                    value={amount}
                    onChange={(e) => setAmount(e.target.value.replace(/\D/g, ''))}
                    onBlur={() => setAmount(String(clampAmount(amount)))}
                    hint="1-1000"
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

                <div className="flex flex-col gap-2 border-t border-line pt-4">
                    <p className="m-0 text-sm text-ink-muted">
                        Бейдж - наклейка з QR, якою людина сідає за стіл сканером, без телефона й
                        без PIN.
                    </p>
                    <Button
                        type="button"
                        variant="outline"
                        disabled={!picked}
                        isLoading={badgeMutation.isPending}
                        onClick={() => void printBadge()}
                    >
                        {picked ? `Надрукувати бейдж: ${picked.full_name}` : 'Надрукувати бейдж'}
                    </Button>
                    {/* Always mounted: a live region inserted with its text is
                        routinely not announced. */}
                    <p
                        aria-live="polite"
                        className={
                            badgeMutation.isError
                                ? 'm-0 text-sm font-semibold text-danger'
                                : 'm-0 text-sm text-ink'
                        }
                    >
                        {badgeMutation.isError
                            ? stationErrorText(badgeMutation.error)
                            : badgeMutation.isSuccess
                              ? `Бейдж для ${badgeMutation.variables.name} надруковано${
                                    badgeMutation.data.printer
                                        ? ` на «${badgeMutation.data.printer}»`
                                        : ''
                                }. Попередній більше не діє.`
                              : ''}
                    </p>
                </div>
            </section>
        </Card>
    );
}
