import type { AssistantPreset } from '@/api/assistant.api';

import { priceLine, stoppedLine, timeLine } from './presets';

interface PresetPickerProps {
    presets: AssistantPreset[];
    value: string | null;
    onChange: (preset: string) => void;
    disabled?: boolean;
}

/**
 * The composer's one control («ПМ-3» A1, A2): three presets side by side,
 * each with its price line and its usual time. A stopped preset stays in its
 * place, says why, and cannot be chosen. Real radio buttons under the cards,
 * so the arrows and a screen reader work as with any radio group.
 */
export default function PresetPicker({ presets, value, onChange, disabled }: PresetPickerProps) {
    return (
        <fieldset
            disabled={disabled}
            className="m-0 grid min-w-0 gap-1 rounded-lg border border-line p-1 sm:grid-cols-3"
        >
            <legend className="sr-only">Набір</legend>
            {presets.map((preset) => {
                const on = preset.id === value;
                return (
                    <label
                        key={preset.id}
                        className={`flex min-h-[44px] flex-col gap-1 rounded-md px-4 py-3 text-sm has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-accent ${
                            on ? 'bg-surface-raised text-ink' : 'text-ink-muted'
                        } ${
                            preset.stopped
                                ? 'cursor-not-allowed'
                                : 'cursor-pointer hover:bg-surface-raised'
                        }`}
                    >
                        <input
                            type="radio"
                            name="assistant-preset"
                            value={preset.id}
                            checked={on}
                            disabled={preset.stopped}
                            onChange={() => onChange(preset.id)}
                            className="sr-only"
                        />
                        <span className="text-base font-semibold">{preset.name}</span>
                        {preset.stopped ? (
                            <span>{stoppedLine(preset)}</span>
                        ) : (
                            <>
                                <span>{priceLine(preset)}</span>
                                <span>{timeLine(preset)}</span>
                            </>
                        )}
                    </label>
                );
            })}
        </fieldset>
    );
}
