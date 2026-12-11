import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { z } from 'zod';

import type { AssistantChoices, AssistantPick } from '@/api/assistant.api';
import type { SessionCheck } from '@/api/foreman.api';
import { foremanKeys } from '@/api/queryKeys';

/**
 * «Модель» and «Рівень роздумів» at the composer («ПМ-2e», plan P-198 D2).
 *
 * The server says what this person may pick (`choices`); the browser keeps the
 * last pick per person between questions and settles it against `choices`
 * on every render, so a model the card took away falls back to the default
 * instead of being sent. The server checks the pick again on every question:
 * the browser only offers.
 */

export const PICK_HINT =
    'Сильніша модель і вищий рівень відповідають довше і швидше витрачають бюджет.';

export const pickKey = (owner: string): string => `assistant:pick:${owner}`;

const PickSchema = z.object({ model: z.string(), effort: z.string() });

/** The stored pick, or null: none, unreadable, or a store that refuses. */
export function readPick(owner: string | null): AssistantPick | null {
    if (owner === null) return null;
    try {
        const raw = window.localStorage.getItem(pickKey(owner));
        if (raw === null) return null;
        const parsed = PickSchema.safeParse(JSON.parse(raw));
        return parsed.success ? parsed.data : null;
    } catch {
        return null;
    }
}

export function writePick(owner: string | null, pick: AssistantPick): void {
    if (owner === null) return;
    try {
        window.localStorage.setItem(pickKey(owner), JSON.stringify(pick));
    } catch {
        // A full or refused store keeps the pick for this page only.
    }
}

/** `wanted` where `choices` allow it, else the server's default pair, else the first offered. */
export function settlePick(
    choices: AssistantChoices | undefined,
    wanted: AssistantPick | null,
): AssistantPick | null {
    if (!choices) return null;
    const { models, default: fallback } = choices;
    const model =
        models.find((row) => row.id === wanted?.model) ??
        models.find((row) => row.id === fallback.model) ??
        models[0];
    if (!model) return null;
    const levels = model.levels.map((level) => level.id);
    const effort =
        wanted && levels.includes(wanted.effort)
            ? wanted.effort
            : levels.includes(fallback.effort)
              ? fallback.effort
              : levels[0];
    return effort === undefined ? null : { model: model.id, effort };
}

/** Whose pick this browser keeps: the signed-in card, from the session the panel already holds. */
function usePickOwner(): string | null {
    const queryClient = useQueryClient();
    const [owner] = useState(() => {
        const session = queryClient.getQueryData<SessionCheck>(foremanKeys.session());
        const id = session?.worker_pk ?? session?.worker_id;
        return id === undefined || id === null || id === '' ? null : String(id);
    });
    return owner;
}

export interface AssistantPickState {
    /** The settled pick; null while the status is not read yet. */
    pick: AssistantPick | null;
    /** The models offered, as options for «Модель». */
    models: { value: string; label: string }[];
    /** The picked model's levels, as options for «Рівень роздумів». */
    levels: { value: string; label: string }[];
    /** More than one choice in all: the pickers are drawn and the pick is sent. */
    offered: boolean;
    setModel: (model: string) => void;
    setEffort: (effort: string) => void;
}

export function useAssistantPick(choices: AssistantChoices | undefined): AssistantPickState {
    const owner = usePickOwner();
    const [wanted, setWanted] = useState<AssistantPick | null>(() => readPick(owner));
    const pick = settlePick(choices, wanted);
    const models = (choices?.models ?? []).map((row) => ({ value: row.id, label: row.name }));
    const picked = choices?.models.find((row) => row.id === pick?.model);
    const levels = (picked?.levels ?? []).map((level) => ({
        value: level.id,
        label: level.name,
    }));

    const keep = (next: AssistantPick | null) => {
        if (next === null) return;
        setWanted(next);
        writePick(owner, next);
    };

    return {
        pick,
        models,
        levels,
        offered: models.length > 1 || levels.length > 1,
        setModel: (model) => keep(settlePick(choices, { model, effort: pick?.effort ?? '' })),
        setEffort: (effort) => keep(settlePick(choices, { model: pick?.model ?? '', effort })),
    };
}
