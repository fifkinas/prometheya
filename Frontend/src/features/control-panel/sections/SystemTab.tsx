import HostLoadPanel from '@/features/control-panel/sections/system/HostLoadPanel';
import MergeRulesPanel from '@/features/control-panel/sections/system/MergeRulesPanel';
import RetentionPanel from '@/features/control-panel/sections/system/RetentionPanel';

/**
 * «Система» — the server itself, from the control panel.
 *
 * Created by «К-N13» (11.09.2026) with one card, the server load, so that the
 * batch's other system settings have a home to land in. Gated like every
 * section here: `access_control_panel` for the panel, `manage_system` for the
 * section (nav.ts) — and the route behind each card checks again.
 *
 * «И-1» adds the rest (database export, the standby, the runbooks) and moves
 * `KioskPasswordCard` here from «Принтери»; until then that card stays where
 * people already find it.
 */
export default function SystemTab() {
    return (
        <div className="flex flex-col gap-6">
            <HostLoadPanel />
            <RetentionPanel />
            <MergeRulesPanel />
        </div>
    );
}
