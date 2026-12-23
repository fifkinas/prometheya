import React, { useId } from 'react';

export interface SelectOption {
    value: string | number;
    label: string;
    disabled?: boolean;
    /**
     * The heading this option is filed under, drawn as an `<optgroup>`.
     *
     * Optional, and absent on nearly every list here: a dropdown of eight
     * weight units is a list, not a filing cabinet. It exists for the battery
     * card's components picker, where the warehouse is one flat run of names —
     * conectors, wire, heat shrink, holders — and «Конектор» over the four
     * connectors is the difference between choosing and hunting.
     *
     * Consecutive options sharing a heading form one group, so the caller
     * decides the order of both the groups and the rows inside them; an option
     * with none is drawn on its own, which is what keeps a sentinel like
     * «Нова комплектуюча…» out of the last group.
     */
    group?: string;
}

/** One `<optgroup>`, or a run of options that belong under no heading. */
interface OptionRun {
    group: string | null;
    options: SelectOption[];
}

/**
 * Fold the flat list into the runs the markup needs.
 *
 * Consecutive and not sorted: sorting here would quietly reorder every list in
 * the application that does not use groups at all.
 */
function optionRuns(options: SelectOption[]): OptionRun[] {
    const runs: OptionRun[] = [];
    for (const option of options) {
        const group = option.group ?? null;
        const last = runs[runs.length - 1];
        if (last?.group === group) last.options.push(option);
        else runs.push({ group, options: [option] });
    }
    return runs;
}

// ComponentPropsWithRef: since React 19 `ref` is a regular prop, so the
// forwardRef wrapper is gone and the ref rides in through {...props}.
export interface SelectProps extends Omit<React.ComponentPropsWithRef<'select'>, 'size'> {
    label?: string;
    error?: string | undefined;
    hint?: string;
    /** See Input.highlight: «this is the field you were sent here to fill in». */
    highlight?: boolean;
    options: SelectOption[];
    placeholder?: string;
    selectSize?: 'sm' | 'md' | 'lg';
}

const sizes = {
    // The compact field measured 38px, six short of what a finger needs.
    // Only below `md`: on a desktop form the density is the point, and
    // `sm` is what a screen full of fields is built out of.
    sm: 'min-h-11 px-4 py-2.5 text-sm rounded-md md:min-h-0',
    md: 'px-5 py-3.5 text-base rounded-md',
    lg: 'px-6 py-4 text-lg rounded-lg',
};

export function Select({
    label,
    error,
    hint,
    highlight = false,
    options,
    placeholder,
    selectSize = 'md',
    className = '',
    id,
    ...props
}: SelectProps) {
    const generatedId = useId();
    const selectId = id || generatedId;
    const errorId = `${selectId}-error`;
    const hintId = `${selectId}-hint`;

    return (
        // min-w-0: the wrapper is often a flex item, and an <input>/<select>
        // carries an intrinsic width — from the `size` attribute or the widest
        // option — that would otherwise keep it from shrinking at all.
        <div className="flex w-full min-w-0 flex-col gap-2">
            {label && (
                <label htmlFor={selectId} className="pl-2 overline">
                    {label}
                </label>
            )}

            <div className="relative">
                <select
                    id={selectId}
                    aria-invalid={error ? true : undefined}
                    aria-describedby={error ? errorId : hint ? hintId : undefined}
                    className={[
                        'w-full appearance-none border bg-surface-raised text-ink transition-colors',
                        'disabled:cursor-not-allowed disabled:opacity-50',
                        sizes[selectSize],
                        error
                            ? 'border-danger'
                            : highlight
                              ? 'border-warning ring-2 ring-warning/20 focus-visible:border-accent'
                              : 'border-line focus-visible:border-accent',
                        'pr-11',
                        className,
                    ].join(' ')}
                    {...props}
                >
                    {placeholder && (
                        <option value="" disabled>
                            {placeholder}
                        </option>
                    )}
                    {optionRuns(options).map((run, index) => {
                        const rows = run.options.map((o) => (
                            <option key={o.value} value={o.value} disabled={o.disabled}>
                                {o.label}
                            </option>
                        ));
                        // The run's position is its identity: a group is named
                        // by the caller and an ungrouped run has no name at all.
                        const key = `run-${index}`;
                        return run.group === null ? (
                            <React.Fragment key={key}>{rows}</React.Fragment>
                        ) : (
                            <optgroup key={key} label={run.group}>
                                {rows}
                            </optgroup>
                        );
                    })}
                </select>

                {/* A custom arrow: the native one stays light in the dark theme
                        and looks out of place. */}
                <span
                    aria-hidden="true"
                    className="pointer-events-none absolute right-4 top-1/2 -translate-y-1/2 text-ink-subtle"
                >
                    ▾
                </span>
            </div>

            {error ? (
                <p id={errorId} role="alert" className="pl-2 text-xs font-semibold text-danger">
                    {error}
                </p>
            ) : hint ? (
                <p id={hintId} className="pl-2 text-xs text-ink-subtle">
                    {hint}
                </p>
            ) : null}
        </div>
    );
}
