import { CardBoundary } from '@/TabletApp/components/CardBoundary';
import AssistantSettingsCard from '@/features/control-panel/sections/system/AssistantSettingsCard';
import BackupPanel from '@/features/control-panel/sections/system/BackupPanel';
import HomeLoginSwitchCard from '@/features/control-panel/sections/system/HomeLoginSwitchCard';
import HostLoadPanel from '@/features/control-panel/sections/system/HostLoadPanel';
import KioskPasswordCard from '@/features/control-panel/sections/system/KioskPasswordCard';
import MergeRulesPanel from '@/features/control-panel/sections/system/MergeRulesPanel';
import PartNamesCard from '@/features/control-panel/sections/system/PartNamesCard';
import RetentionPanel from '@/features/control-panel/sections/system/RetentionPanel';
import ShiftScheduleCard from '@/features/control-panel/sections/system/ShiftScheduleCard';
import WorkBreaksCard from '@/features/control-panel/sections/system/WorkBreaksCard';
import { rankOf, SUPERVISOR_RANK } from '@/lib/roles';

/**
 * «Система» — the server itself, from the control panel.
 *
 * Created by «К-N13» (11.09.2026) with one card, the server load, so that the
 * batch's other system settings have a home to land in. Gated like every
 * section here: `access_control_panel` for the panel, `manage_system` for the
 * section (nav.ts) — and the route behind each card checks again.
 *
 * «Зберігання даних» has a door of its own since «Ш-5» (16.10.2026): rank 5 and
 * up, «Керівник зміни», «Директор», «Програміст», whatever is ticked on a card.
 * Below it the card is not drawn — a card that answers 403 is worse than none
 * (the «Л-2d» rule) — and one line in its place says who changes the windows.
 * Under view-as the rank is the viewed person's, as every door reads it.
 *
 * «Перерви на заводі» («ХК-7», 18.10.2026): the breaks the door's net time
 * subtracts, as dated rows. The section is `manage_system`, the right its
 * writes check, so the card is always drawn here.
 *
 * «И-1» (18.10.2026) added «Резервна копія», drawn for the «Програміст» card
 * alone (its routes are behind `RequireProgrammer`; nobody else is told it
 * exists, since there is nothing they could do with it), and moved
 * `KioskPasswordCard` here from «Принтери» with its gates unchanged: the
 * section's own `manage_system`, the emergency reset from rank 5. The copies
 * stand right after the server's load; the tablet password stays last, after
 * the breaks, as device administration was last on the printers tab too.
 *
 * «Доступи та офбординг» («И-5b») and «Hik-Connect» («ХК-3») moved out on
 * «Р-27» pass 3: their subject is access and keys, and «Панель» gives that a
 * section of its own, «Безпека» (`SecurityTab`).
 *
 * «Початок зміни» («ТГ-1», 05.11.2026) stands above the breaks, its neighbour in
 * the plant's day: `manage_system`, the right its route checks.
 *
 * «Назви деталей» («Р-25g-d», 12.11.2026): the layer labels and the plant's
 * part-name rules, plant-wide, and the models on the tables that lag behind
 * them. `manage_system`, the right its routes check; it stands after the
 * breaks, before the tablet password.
 *
 * «Вхід з дому для працівників» («СК-45», 16.11.2026) closes «Робочий день»:
 * the plant's switch for the door from home, `manage_system`, the right its
 * route checks.
 *
 * «Асистент» («ПМ-1a», 10.12.2026) closes «Стан»: the month's questions and
 * tokens and the assistant's five settings. Drawn only for a holder of
 * `manage_assistant`, the right its routes check since «ПМ-1a» S3 — for
 * anybody else the card is absent, not disabled: it shows money.
 *
 * Every card sits in its own `CardBoundary`: one card that throws says so and
 * the rest of the tab keeps working.
 */
interface SystemTabProps {
    viewerRole: string;
    viewerRank: number | null | undefined;
    /**
     * «Р-27d» 3d-3: which cards this mount draws — «Стан» (load, backup,
     * retention), «Робочий день» (the merge rules, the shift's start, the
     * breaks, the door from home), «Пароль планшетів» for «Пристрої»,
     * «Назви деталей» for «Каталог». Absent — all nine.
     */
    part?: SystemPart | undefined;
    /** `manage_assistant`: the card «Асистент» is drawn only for its holder. */
    canManageAssistant?: boolean | undefined;
}

export type SystemPart = 'state' | 'workday' | 'kiosk' | 'parts';

const RETENTION_DOOR_LINE = 'Вікна зберігання даних змінюють керівник зміни, директор і програміст';

export default function SystemTab({
    viewerRole,
    viewerRank,
    part,
    canManageAssistant = false,
}: SystemTabProps) {
    const rank = rankOf(viewerRank, viewerRole);
    const mayKeep = rank >= SUPERVISOR_RANK;
    const shows = (which: SystemPart) => part === undefined || part === which;
    return (
        <div className="flex flex-col gap-6">
            {shows('state') && (
                <CardBoundary name="Навантаження сервера">
                    <HostLoadPanel />
                </CardBoundary>
            )}
            {shows('state') && viewerRole === 'programmer' && (
                <CardBoundary name="Резервна копія">
                    <BackupPanel />
                </CardBoundary>
            )}
            {shows('state') &&
                (mayKeep ? (
                    <CardBoundary name="Зберігання даних">
                        <RetentionPanel />
                    </CardBoundary>
                ) : (
                    <p className="rounded-lg border border-line px-4 py-3 text-sm text-ink-muted">
                        {RETENTION_DOOR_LINE}
                    </p>
                ))}
            {shows('state') && canManageAssistant && (
                <CardBoundary name="Асистент">
                    <AssistantSettingsCard />
                </CardBoundary>
            )}
            {shows('workday') && (
                <>
                    <CardBoundary name="Правила злиття явки">
                        <MergeRulesPanel />
                    </CardBoundary>
                    <CardBoundary name="Початок зміни">
                        <ShiftScheduleCard />
                    </CardBoundary>
                    <CardBoundary name="Перерви на заводі">
                        <WorkBreaksCard />
                    </CardBoundary>
                    <CardBoundary name="Вхід з дому для працівників">
                        <HomeLoginSwitchCard />
                    </CardBoundary>
                </>
            )}
            {shows('parts') && (
                <CardBoundary name="Назви деталей">
                    <PartNamesCard />
                </CardBoundary>
            )}
            {shows('kiosk') && (
                <CardBoundary name="Пароль планшетів">
                    <KioskPasswordCard canEmergencyReset={rank >= SUPERVISOR_RANK} />
                </CardBoundary>
            )}
        </div>
    );
}
