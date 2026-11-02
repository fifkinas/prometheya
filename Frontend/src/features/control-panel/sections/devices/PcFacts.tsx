import type { StationPc } from '@/api/devices.api';

import { agentLine, kioskLine, uptimeText } from './words';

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
    Partial<Pick<StationPc, 'page'>>;

/**
 * What the PC said about itself on its last poll, one labelled fact each.
 *
 * Labelled pairs rather than one dotted line: five facts in a row separated by
 * dots read as one long word at arm's length, and the reader is looking for one
 * of them — the table, or the address to SSH to.
 */
export default function PcFacts({ pc }: { pc: Facts }) {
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

    if (facts.length === 0) return null;
    return (
        <dl className="m-0 flex flex-wrap gap-x-5 gap-y-1 text-sm">
            {facts.map((fact) => (
                <div key={fact.label} className="flex min-w-0 gap-1.5">
                    <dt className="text-ink-subtle">{fact.label}</dt>
                    <dd className={`m-0 ${fact.warn ? 'font-semibold text-warning' : 'text-ink'}`}>
                        {fact.value}
                    </dd>
                </div>
            ))}
        </dl>
    );
}
