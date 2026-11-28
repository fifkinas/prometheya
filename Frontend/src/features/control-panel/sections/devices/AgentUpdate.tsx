import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { devicesApi, type AgentRelease, type StationPc } from '@/api/devices.api';
import { staffKeys } from '@/api/queryKeys';
import { Button, Select, Switch } from '@/components/ui';
import { stationErrorText } from '@/features/stations/stationErrors';

import {
    AGENT_AUTO_SWITCH,
    AGENT_CANARY_LABEL,
    AGENT_UNSIGNED,
    AGENT_UPDATE_HOLD,
    AGENT_UPDATE_NOW,
    agentUpdateLine,
} from './words';

const TONE = {
    muted: 'text-sm text-ink-muted',
    good: 'text-sm text-success',
    bad: 'text-sm font-semibold text-danger',
    warn: 'text-sm font-semibold text-warning',
} as const;

/** The states a PC's own hold means something in: it can update itself, and there is a release. */
const HOLDABLE = new Set([
    'newest',
    'waits',
    'canary',
    'held',
    'done',
    'failed',
    'deferred',
    'halted',
]);

/**
 * «ПГ-6b», P-175 D12: one line under the agent's version, «Оновити зараз»
 * where the PC waits and is online, and «Не оновлювати цей ПК».
 *
 * No toast either way. A press that went through turns the line into
 * «Агент оновлюється…» at the next repaint; a refused one says the server's
 * sentence here, beside the button — the table and the minutes are the
 * answer to «why not now» — and the line stays as it was (invariant 29).
 */
export function AgentUpdateLine({
    pc,
    release,
}: {
    pc: Pick<StationPc, 'agent_id' | 'agent_update'>;
    release: AgentRelease | null | undefined;
}) {
    const queryClient = useQueryClient();
    const [refusal, setRefusal] = useState<string | null>(null);
    const refresh = () => void queryClient.invalidateQueries({ queryKey: staffKeys.devices() });

    const press = useMutation({
        mutationFn: () => devicesApi.updateAgent(pc.agent_id),
        onMutate: () => setRefusal(null),
        onSuccess: refresh,
        onError: (error) => setRefusal(stationErrorText(error)),
    });
    const hold = useMutation({
        mutationFn: (held: boolean) => devicesApi.setUpdateHold(pc.agent_id, held),
        onMutate: () => setRefusal(null),
        onSuccess: refresh,
        onError: (error) => setRefusal(stationErrorText(error)),
    });

    const update = pc.agent_update;
    if (!update || !release) return null;
    const line = agentUpdateLine(update, release.auto);
    const holdable = release.signed && HOLDABLE.has(update.state);
    if (!line && !holdable) return null;

    return (
        <div className="flex min-w-0 flex-col gap-1.5">
            {line && (
                <span role="status" className={TONE[line.tone]}>
                    {line.text}
                </span>
            )}
            {(update.can_update || holdable) && (
                <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
                    {update.can_update && (
                        <Button
                            variant="outline"
                            size="sm"
                            isLoading={press.isPending}
                            onClick={() => press.mutate()}
                        >
                            {AGENT_UPDATE_NOW}
                        </Button>
                    )}
                    {holdable && (
                        <Switch
                            checked={update.held}
                            disabled={hold.isPending}
                            onChange={(held) => hold.mutate(held)}
                            label={<span className="font-normal">{AGENT_UPDATE_HOLD}</span>}
                            className="justify-start"
                        />
                    )}
                </div>
            )}
            {refusal && (
                <span role="alert" className="text-sm font-semibold text-danger">
                    {refusal}
                </span>
            )}
        </div>
    );
}

/**
 * The strip above the PCs (D8, D10, D12): the switch and the PC that goes
 * first, or — in a build with no signature — the one sentence that says the
 * server offers nothing, instead of a switch that would switch nothing.
 */
export function AgentUpdatesStrip({
    release,
    pcs,
}: {
    release: AgentRelease;
    pcs: readonly Pick<StationPc, 'agent_id' | 'name' | 'agent_update'>[];
}) {
    const queryClient = useQueryClient();
    const [refusal, setRefusal] = useState<string | null>(null);
    const save = useMutation({
        mutationFn: (change: { auto?: boolean; canary_id?: number | null }) =>
            devicesApi.setAgentUpdates(change),
        onMutate: () => setRefusal(null),
        onSuccess: () => void queryClient.invalidateQueries({ queryKey: staffKeys.devices() }),
        onError: (error) => setRefusal(stationErrorText(error)),
    });

    if (!release.signed) {
        return (
            <p role="status" className="m-0 text-sm font-semibold text-ink-muted">
                {AGENT_UNSIGNED}
            </p>
        );
    }

    // Only a PC that updates itself can go first.
    const candidates = pcs.filter(
        (pc) =>
            pc.agent_update &&
            pc.agent_update.state !== 'old_agent' &&
            pc.agent_update.state !== 'unsigned',
    );
    const lowest = release.canary_id === null && release.canary_name ? release.canary_name : null;
    const options = [
        {
            value: '',
            label: lowest ? `ПК з найменшим номером — «${lowest}»` : 'ПК з найменшим номером',
        },
        ...candidates.map((pc) => ({ value: pc.agent_id, label: pc.name })),
    ];

    return (
        <div className="flex min-w-0 flex-col gap-2">
            <div className="flex flex-wrap items-end gap-x-6 gap-y-3">
                <Switch
                    checked={release.auto}
                    disabled={save.isPending}
                    onChange={(auto) => save.mutate({ auto })}
                    label={AGENT_AUTO_SWITCH}
                    className="justify-start"
                />
                {release.auto && candidates.length > 1 && (
                    <div className="w-full max-w-xs">
                        <Select
                            label={AGENT_CANARY_LABEL}
                            value={release.canary_id ?? ''}
                            options={options}
                            disabled={save.isPending}
                            onChange={(event) =>
                                save.mutate({
                                    canary_id:
                                        event.target.value === ''
                                            ? null
                                            : Number(event.target.value),
                                })
                            }
                        />
                    </div>
                )}
            </div>
            {refusal && (
                <span role="alert" className="text-sm font-semibold text-danger">
                    {refusal}
                </span>
            )}
        </div>
    );
}
