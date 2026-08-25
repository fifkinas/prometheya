import { useState } from 'react';

import type { StaffMember } from '@/api/admin.api';
import type { LiveAttendanceRow } from '@/api/director.api';
import { Card, Collapsible, EmptyState } from '@/components/ui';
import PeopleList from '@/features/control-panel/sections/people/PeopleList';
import PersonCard from '@/features/control-panel/sections/people/PersonCard';
import ArchivedWorkersPanel from '@/features/staff/ArchivedWorkersPanel';
import RegisterWorkerPanel from '@/features/staff/RegisterWorkerPanel';

interface PeopleTabProps {
    workers: StaffMember[];
    liveAttendance: LiveAttendanceRow[];
    canGrantElite: boolean;
    canOverrideAttendance: boolean;
    /** Whether the viewer may add people — the form is folded away without it. */
    canRegister: boolean;
    /** Whether the viewer may remove people — HR adds but does not archive. */
    canArchive: boolean;
    viewerCode: string | null;
    viewerRole: string;
    attDate: string;
    loadData: () => void;
    /**
     * A person the global search asked for, opened as if they had been tapped.
     *
     * The panel puts it back to null every time the palette opens, so asking
     * for the same person twice still registers as a change here.
     */
    focusWorkerId?: number | null;
}

/**
 * «Люди» — one section for everything about one person.
 *
 * The owner, 21.08.2026: the panel is «не интуитивно понятный, просто ужас».
 * Part of why was that dealing with a person meant knowing which of three
 * sections they lived in — «Штат» to register them, «HR-календар» to mark them,
 * «Журнал» to see what was done to them — and their dossier opened from a
 * roster in a fourth. A list on the left, the person on the right, and the five
 * things you can want to know as tabs.
 *
 * «HR-календар» stays where it is: it answers a different question — a whole
 * day at once, not a whole person.
 */
export default function PeopleTab({
    workers,
    liveAttendance,
    canGrantElite,
    canOverrideAttendance,
    canRegister,
    canArchive,
    viewerCode,
    viewerRole,
    attDate,
    loadData,
    focusWorkerId = null,
}: PeopleTabProps) {
    const [selectedId, setSelectedId] = useState<number | null>(null);
    // Looked up rather than stored: the roster refetches every couple of
    // minutes, and holding the object would pin a copy from before the last
    // save. Somebody archived while selected simply falls out of the list.
    const selected = workers.find((w) => w.id === selectedId) ?? null;

    // Adjusted during the render that brings the request in, not from an
    // effect: an effect would draw «Оберіть людину» once and replace it on the
    // next frame, which on a tablet reads as the panel opening and then
    // changing its mind.
    // Starts at null rather than at the incoming value: the section mounts
    // when the panel switches to it, which is AFTER the palette has already
    // named the person, so a request that arrives with the mount is the normal
    // case and has to be honoured too.
    const [lastFocus, setLastFocus] = useState<number | null>(null);
    if (focusWorkerId !== lastFocus) {
        setLastFocus(focusWorkerId);
        if (focusWorkerId !== null) setSelectedId(focusWorkerId);
    }

    return (
        <div className="flex flex-col gap-6">
            <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,320px)_minmax(0,1fr)]">
                <Card padding="sm" className="lg:sticky lg:top-4">
                    <PeopleList
                        workers={workers}
                        selectedId={selectedId}
                        onSelect={setSelectedId}
                    />
                </Card>

                {selected ? (
                    // Remounted per person on purpose: the dossier hook
                    // snapshots its subject and the day's marks on mount, and
                    // carrying one person's half-typed correction over to the
                    // next one is exactly the bug the snapshot exists to avoid.
                    <PersonCard
                        key={selected.id}
                        worker={selected}
                        canGrantElite={canGrantElite}
                        canOverrideAttendance={canOverrideAttendance}
                        canEditContacts={canRegister}
                        viewerCode={viewerCode}
                        viewerRole={viewerRole}
                        liveAttendance={liveAttendance}
                        attDate={attDate}
                        loadData={loadData}
                        onClosed={() => setSelectedId(null)}
                    />
                ) : (
                    <EmptyState
                        title="Оберіть людину"
                        description="Знайдіть її у списку зліва — за прізвищем або за табельним номером. Праворуч відкриються дані, явка, виробіток, права та журнал."
                    />
                )}
            </div>

            {/* Both fold: the roster above is what this section is for, and the
                form that adds a person is used once a month. The archive sits
                under it because a number refused as «закріплений за…» is
                answered there and nowhere else. */}
            {canRegister && (
                <Collapsible title="Новий працівник" storageKey="people_fold_register">
                    <RegisterWorkerPanel />
                </Collapsible>
            )}
            {canArchive && (
                <Collapsible title="Архів" storageKey="people_fold_archive">
                    <ArchivedWorkersPanel />
                </Collapsible>
            )}
        </div>
    );
}
