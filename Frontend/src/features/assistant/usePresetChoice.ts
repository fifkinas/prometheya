import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';

import type { AssistantPreset } from '@/api/assistant.api';
import type { SessionCheck } from '@/api/foreman.api';
import { foremanKeys } from '@/api/queryKeys';

import { EVERYDAY } from './presets';

/**
 * The composer's preset («ПМ-3» A1, plan P-214), in place of «ПМ-2e»'s two
 * pickers. The browser keeps the last choice per person between questions;
 * it is settled against the server's list on every render, so a preset the
 * month's money has stopped falls back to «Повсякденні задачі». The server
 * checks the preset again on every question: the browser only offers.
 */

export const presetKey = (owner: string): string => `assistant:preset:${owner}`;

/** The stored preset id, or null: none, or a store that refuses. */
export function readPreset(owner: string | null): string | null {
    if (owner === null) return null;
    try {
        return window.localStorage.getItem(presetKey(owner));
    } catch {
        return null;
    }
}

function writePreset(owner: string | null, preset: string): void {
    if (owner === null) return;
    try {
        window.localStorage.setItem(presetKey(owner), preset);
    } catch {
        // A full or refused store keeps the choice for this page only.
    }
}

/** `wanted` while it is offered and not stopped, else the first preset, else the first open one. */
export function settlePreset(
    presets: AssistantPreset[] | undefined,
    wanted: string | null,
): string | null {
    if (!presets || presets.length === 0) return null;
    const open = presets.filter((preset) => !preset.stopped);
    const pick =
        open.find((preset) => preset.id === wanted) ??
        open.find((preset) => preset.id === EVERYDAY) ??
        open[0] ??
        presets.find((preset) => preset.id === EVERYDAY) ??
        presets[0];
    return pick?.id ?? null;
}

/** Whose choice this browser keeps: the signed-in card, from the session the panel holds. */
function useOwner(): string | null {
    const queryClient = useQueryClient();
    const [owner] = useState(() => {
        const session = queryClient.getQueryData<SessionCheck>(foremanKeys.session());
        const id = session?.worker_pk ?? session?.worker_id;
        return id === undefined || id === null || id === '' ? null : String(id);
    });
    return owner;
}

export interface PresetChoice {
    /** The settled preset id; null while the status is not read yet. */
    preset: string | null;
    choose: (preset: string) => void;
}

export function usePresetChoice(presets: AssistantPreset[] | undefined): PresetChoice {
    const owner = useOwner();
    const [wanted, setWanted] = useState<string | null>(() => readPreset(owner));
    return {
        preset: settlePreset(presets, wanted),
        choose: (preset) => {
            setWanted(preset);
            writePreset(owner, preset);
        },
    };
}
