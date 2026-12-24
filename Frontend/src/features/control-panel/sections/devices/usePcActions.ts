import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import { devicesApi, type StationCard } from '@/api/devices.api';
import { productionKeys, staffKeys } from '@/api/queryKeys';
import { staffApi, type EnrollmentCode, type TestPrintMode } from '@/api/staff.api';
import { useConfirm, useToast } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

import { testPrintSent } from '../printers/testPrintWords';

/** What a PC's actions need to know about it — both screens' PC rows carry it. */
export interface PcForActions {
    agent_id: number;
    name: string;
    printers: readonly Pick<StationCard, 'workplaces'>[];
}

/** The tables a PC's printers serve, named for a confirm that says what stops. */
function tablesOf(pc: PcForActions): string[] {
    return pc.printers.flatMap((card) => card.workplaces.map((w) => `«${w.label_uk}»`));
}

/**
 * The PC's own acts, shared by «Пристрої» and «Принтери столів» («С-3»).
 *
 * One hook because the two screens show the same PC to two rights, and a PC
 * revoked from one must read revoked on the other the moment it happens: every
 * write here invalidates `staffKeys.printers()`, the prefix both lists sit under.
 *
 * The code is held here and nowhere else — one PC at a time, because it is
 * shown for the machine somebody is standing in front of.
 */
export function usePcActions() {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();
    const [shownCode, setShownCode] = useState<EnrollmentCode | null>(null);

    const refresh = () => {
        void queryClient.invalidateQueries({ queryKey: staffKeys.printers() });
        // An attach or a forget moves a table's printer.
        void queryClient.invalidateQueries({ queryKey: productionKeys.workplaces() });
    };

    const fail = (error: unknown) => toast.error(stationErrorText(error), 8000);

    const newCode = useMutation({
        mutationFn: (agentId: number) => staffApi.newEnrollmentCode(agentId),
        onSuccess: (code) => {
            setShownCode(code);
            refresh();
        },
        onError: fail,
    });

    const revoke = useMutation({
        mutationFn: (agentId: number) => staffApi.revokePrintAgent(agentId),
        onSuccess: () => {
            setShownCode(null);
            refresh();
        },
        onError: fail,
    });

    // «ПГ-2»: no confirmation — «Відкликати» undoes it — and no toast: the row
    // itself turns to «на зв'язку» at the PC's next poll. A refusal says the
    // server's sentence and the row stays as it was.
    const restore = useMutation({
        mutationFn: (agentId: number) => staffApi.restorePrintAgent(agentId),
        onSuccess: refresh,
        onError: fail,
    });

    const forget = useMutation({
        mutationFn: (agentId: number) => devicesApi.forgetPc(agentId),
        onSuccess: refresh,
        onError: fail,
    });

    // Slow on purpose: the answer is whether a label came out, which a queue
    // receipt does not give.
    const testPrint = useMutation({
        networkMode: 'always',
        mutationFn: ({ code, mode }: { code: string; mode: TestPrintMode | undefined }) =>
            staffApi.testPrint(code, mode),
        onSuccess: (result, { mode }) => {
            refresh();
            toast.success(testPrintSent(mode, result.device), 6000);
        },
        onError: fail,
    });

    const askRevoke = async (pc: PcForActions) => {
        const tables = tablesOf(pc);
        const yes = await confirm({
            title: `Відкликати ПК «${pc.name}»?`,
            message:
                (tables.length > 0
                    ? tables.length === 1
                        ? `Стіл ${tables[0]} одразу перестане друкувати етикетки. `
                        : `Столи ${tables.join(', ')} одразу перестануть друкувати етикетки. `
                    : 'ПК одразу перестане звітувати про себе. ') +
                'Повернути його можна новим кодом реєстрації - для цього треба підійти до ПК.',
            confirmLabel: 'Відкликати',
            danger: true,
        });
        if (yes) revoke.mutate(pc.agent_id);
    };

    const askForget = async (pc: PcForActions) => {
        const yes = await confirm({
            title: `Забути ПК «${pc.name}»?`,
            message:
                'Рядок ПК, його назва і список його пристроїв зникнуть з панелі. Щоб повернути ПК, його додають знову через «Додати ПК» і вводять на ньому новий код.',
            confirmLabel: 'Забути ПК',
            danger: true,
        });
        if (yes) forget.mutate(pc.agent_id);
    };

    return {
        shownCode,
        setShownCode,
        newCode,
        revoke,
        restore,
        forget,
        testPrint,
        askRevoke,
        askForget,
        refresh,
    };
}
