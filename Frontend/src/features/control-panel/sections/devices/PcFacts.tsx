import type { ReactNode } from 'react';

import type { StationPc } from '@/api/devices.api';

import { agentLine, kioskLine, uptimeText, wakeReadyLine } from './words';

type Facts = Pick<
    StationPc,
    | 'label_uk'
    | 'hostname'
    | 'address'
    | 'agent_version'
    | 'reports_devices'
    | 'kiosk_units'
    | 'screens_open'
    | 'uptime_seconds'
    | 'state'
> &
    Partial<Pick<StationPc, 'page' | 'wake_ready'>>;

/**
 * What the PC said about itself on its last poll, one labelled fact each.
 *
 * Labelled pairs rather than one dotted line: five facts in a row separated by
 * dots read as one long word at arm's length, and the reader is looking for one
 * of them — the table, or the address to SSH to.
 */
export default function PcFacts({
    pc,
    agentUpdate,
}: {
    pc: Facts;
    /**
     * «ПГ-6b»: the update line, drawn right under the facts and above the wake
     * line — whose «це показує агент від 1.2» points at it.
     */
    agentUpdate?: ReactNode;
}) {
    const agent = agentLine(pc);
    const uptime = pc.state === 'online' ? uptimeText(pc.uptime_seconds) : null;
    const facts: { label: string; value: string; warn?: boolean }[] = [];
    // The hostname stands beside the name only when somebody gave the PC one;
    // an unnamed PC is already called by it.
    if (pc.label_uk && pc.hostname) facts.push({ label: 'У мережі', value: pc.hostname });
    if (pc.agent_version) facts.push({ label: 'Екран', value: kioskLine(pc) });
    if (pc.address) facts.push({ label: 'Адреса', value: pc.address });
    if (uptime) facts.push({ label: 'Увімкнений', value: uptime });
    if (agent) facts.push({ label: 'Агент', value: agent.text, warn: agent.stale });

    // «ПГ-3a»: every PC row says whether the panel can switch it on; a server
    // before it sends nothing, and nothing is said.
    const wake = pc.wake_ready ? wakeReadyLine(pc.wake_ready) : null;

    if (facts.length === 0 && !wake && !agentUpdate) return null;
    return (
        <>
            {facts.length > 0 && (
                <dl className="m-0 flex flex-wrap gap-x-5 gap-y-1 text-sm">
                    {facts.map((fact) => (
                        <div key={fact.label} className="flex min-w-0 gap-1.5">
                            <dt className="text-ink-subtle">{fact.label}</dt>
                            <dd
                                className={`m-0 ${fact.warn ? 'font-semibold text-warning' : 'text-ink'}`}
                            >
                                {fact.value}
                            </dd>
                        </div>
                    ))}
                </dl>
            )}
            {agentUpdate}
            {wake && (
                <span
                    className={`text-sm ${wake.warn ? 'font-semibold text-warning' : 'text-ink-muted'}`}
                >
                    {wake.text}
                </span>
            )}
        </>
    );
}
