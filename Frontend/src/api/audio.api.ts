import { z } from 'zod';

import { api } from '@/api/client';
import { validate, validateList } from '@/api/validate';

/**
 * The shop floor's sound: the radio, the daily announcements, and the two
 * settings both of them share (`/api/v1/audio`, all behind MANAGE_SYSTEM).
 *
 * What this replaced is worth remembering when reading the shapes below. The
 * radio could only be changed by SSHing to the server and talking to MPD; the
 * announcements were a JSON file next to a systemd unit, and each new one
 * meant a browser tab at ElevenLabs and an scp. Every field here exists so
 * that whole errand becomes a form.
 */

// ==========================================
// ZOD SCHEMAS
// ==========================================

export const RadioStationSchema = z.object({
    id: z.number(),
    name: z.string(),
    stream_url: z.string(),
    sort_order: z.number(),
});
export type RadioStation = z.infer<typeof RadioStationSchema>;

/**
 * What MPD is doing, or why nobody can tell.
 *
 * `available: false` is an ordinary answer, not an error: the music server
 * lives on the host and the container reaches it over a port the plant's
 * firewall may still be closing. The station list comes back either way, and
 * announcements are unaffected — they duck the radio through PulseAudio, not
 * through MPD.
 */
export const RadioStatusSchema = z.object({
    available: z.boolean(),
    reason: z.string().optional(),
    state: z.string().optional(),
    volume: z.number().optional(),
    stream_url: z.string().optional(),
    /** Which of our stations that stream is, when it is one of ours. */
    station_id: z.number().nullable().optional(),
    /** The track title the stream announces, when it announces one. */
    now_playing: z.string().optional(),
    stations: z.array(RadioStationSchema),
});
export type RadioStatus = z.infer<typeof RadioStatusSchema>;

export const AnnouncementSlotSchema = z.object({
    id: z.number(),
    /** «10:20» — the server formats it, so the panel never parses a time. */
    time: z.string(),
    text: z.string(),
    enabled: z.boolean(),
    chime: z.boolean(),
    /**
     * This slot's own playback loudness in percent, or null for «як загальна»
     * — the slot follows the plant-wide gain, including when it later moves.
     */
    gain: z.number().nullable(),
    /**
     * This slot's own reading speed in percent, or null for «як загальний» —
     * the slot follows the plant-wide tempo, including when it later moves.
     * Unlike the loudness this one is baked into the recording, so changing it
     * is what makes the row stale.
     */
    tempo: z.number().nullable(),
    has_audio: z.boolean(),
    /** Recorded from wording, or in a voice, that no longer applies. */
    stale: z.boolean(),
    voice_id: z.string().nullable(),
    /**
     * Where the recording came from. An 'upload' is a file somebody made and
     * sent up, and its text is a caption rather than a script — which is why
     * the server never calls one stale and the panel never offers to redo it
     * behind their back.
     */
    audio_source: z.enum(['tts', 'upload']),
    /**
     * Goes into the recording's URL as `?v=` — a new value means a new URL and
     * the browser's media cache cannot answer with the replaced recording.
     */
    audio_version: z.number(),
});
export type AnnouncementSlot = z.infer<typeof AnnouncementSlotSchema>;

export const VoiceSchema = z.object({
    voice_id: z.string(),
    name: z.string(),
    /**
     * «чоловічий» / «жіночий», translated on the server from ElevenLabs'
     * own labels. Optional because the account states it for some voices and
     * not others, and an invented answer is worse than none.
     */
    gender: z.string().optional(),
});
export type Voice = z.infer<typeof VoiceSchema>;

export const AudioSettingsSchema = z.object({
    voice_id: z.string().nullable(),
    /** How loud the radio stays while somebody is being announced, in percent. */
    duck_percent: z.number(),
    /**
     * How much louder than the recording an announcement leaves the speakers,
     * in percent. 100 is the file as it was made; the plant runs at 250.
     */
    announce_gain: z.number(),
    /**
     * How fast the synthesiser reads, in percent of its natural pace. Baked
     * into the mp3 when a slot is recorded, unlike the two loudness knobs — so
     * changing it makes stale, on purpose, every recording that follows it.
     * A slot carrying its own `tempo` does not, and is left alone.
     */
    speech_tempo: z.number(),
    /** Whether somebody has uploaded a gong, as opposed to the packaged one. */
    custom_gong: z.boolean(),
    /** Cache-buster for `gongUrl` — same job as a slot's `audio_version`. */
    gong_version: z.number(),
    /** Whether the server has an ElevenLabs key at all. */
    elevenlabs_configured: z.boolean(),
});
export type AudioSettings = z.infer<typeof AudioSettingsSchema>;

export interface SlotPayload {
    time: string;
    text: string;
    enabled: boolean;
    chime: boolean;
    /**
     * Own loudness in percent (100–300), or null for «як загальна». The PUT
     * replaces the whole row, so EVERY editor — the enable toggle included —
     * must send this back or the server rightly reads its absence as a clear.
     */
    gain: number | null;
    /**
     * Own reading speed in percent (60–110), or null for «як загальний». Sent
     * back by every editor for the same reason as `gain` — and a changed one
     * re-records the slot by default, since the speed is baked into the mp3
     * and a row saved without that would be stale on arrival.
     */
    tempo: number | null;
    /**
     * Whether to record the words as part of saving them.
     *
     * `null` is the rule that was here before the switch existed — record when
     * the text changed, leave the mp3 alone when it did not — and it is what
     * every caller that has no opinion sends: the enable toggle, the loudness
     * editor. `true` re-records unchanged words; `false` saves them silently,
     * which is how a typo gets fixed without paying for a new recording.
     */
    synthesize?: boolean | null;
}

export interface StationPayload {
    name: string;
    stream_url: string;
    sort_order: number;
}

/** A saved slot, plus the sentence to show when the words saved and the audio did not. */
export interface SlotSaved {
    data: AnnouncementSlot;
    warning: string | null;
}

// ==========================================
// CALLS
// ==========================================

/**
 * The `<audio src>` for one slot's recording.
 *
 * A relative path rather than a Blob: it is the same trick `workerPhotoUrl`
 * uses — the cookie rides along because the path is same-origin, and in
 * development Vite proxies it — and a GET the browser fetches itself needs no
 * object URL to revoke. `preview-text` below is the one that cannot do this,
 * because its request is a POST, and that is the whole reason `media-src`
 * carries `blob:` in `nginx-ssl.conf`.
 *
 * `version` is the slot's `audio_version`, and it is what actually keeps the
 * playback honest. The route answers `no-store`, but Chrome's media cache
 * ignores that for `<audio>`/`new Audio()` often enough that ▶ after
 * «Озвучити» replayed the previous voice — the exact bug the photographs had,
 * fixed the exact same way: a changed recording changes the URL.
 */
export function slotAudioUrl(slotId: number, version: number): string {
    return `/api/v1/audio/slots/${slotId}/audio?v=${version}`;
}

/**
 * The chime that plays before an announcement — whichever one is in force.
 * `version` is the settings' `gong_version`, for the same media-cache reason
 * as `slotAudioUrl`.
 */
export function gongUrl(version: number): string {
    return `/api/v1/audio/gong?v=${version}`;
}

/**
 * One fixed sentence in one voice, for auditioning it at this desk.
 *
 * A path and not a blob, for the same reason as `slotAudioUrl`. The
 * consequence either way is that a refusal arrives as a media error with no
 * words in it — `VoicePicker` re-asks for the same URL through the API client
 * to learn what the server actually said.
 *
 * Cached hard by the server once the clip exists, unlike a slot recording:
 * these bytes never change, because the sentence never does.
 */
export function voicePreviewUrl(voiceId: string): string {
    return `/api/v1/audio/voices/${encodeURIComponent(voiceId)}/preview`;
}

/**
 * GET /audio/quota («К-N14»): how much of the ElevenLabs character allowance
 * is used. Three shapes, each drawn differently — no key at all, a key but no
 * figure (ElevenLabs did not answer: the panel says the figure is unknown and
 * never shows an old one), and the figure with the server's verdict on it.
 */
export const AudioQuotaSchema = z.union([
    z.object({ configured: z.literal(false), known: z.literal(false) }),
    z.object({ configured: z.literal(true), known: z.literal(false) }),
    z.object({
        configured: z.literal(true),
        known: z.literal(true),
        character_count: z.number(),
        character_limit: z.number(),
        next_character_count_reset_unix: z.number().nullable(),
        used_percent: z.number(),
        level: z.enum(['ok', 'warning', 'critical']),
    }),
]);
export type AudioQuota = z.infer<typeof AudioQuotaSchema>;

export const audioApi = {
    getQuota: async (): Promise<AudioQuota> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/audio/quota');
        return validate(AudioQuotaSchema, res.data, 'audio/quota');
    },

    getRadioStatus: async (): Promise<RadioStatus> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/audio/radio/status');
        return validate(RadioStatusSchema, res.data, 'audio/radio/status');
    },

    playStation: (stationId: number) =>
        api.post<{ status: string; message: string }>(`/api/v1/audio/radio/play/${stationId}`),

    setRadioVolume: (percent: number) =>
        api.put<{ status: string; message: string }>('/api/v1/audio/radio/volume', { percent }),

    addStation: (payload: StationPayload) =>
        api.post<{ status: string }>('/api/v1/audio/stations', payload),

    editStation: (stationId: number, payload: StationPayload) =>
        api.put<{ status: string }>(`/api/v1/audio/stations/${stationId}`, payload),

    deleteStation: (stationId: number) =>
        api.delete<{ status: string }>(`/api/v1/audio/stations/${stationId}`),

    getSlots: async (): Promise<AnnouncementSlot[]> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/audio/slots');
        return validateList(AnnouncementSlotSchema, res.data ?? [], 'audio/slots');
    },

    addSlot: async (payload: SlotPayload): Promise<SlotSaved> => {
        const res = await api.post<{ data: unknown; warning: string | null }>(
            '/api/v1/audio/slots',
            payload,
        );
        return {
            data: validate(AnnouncementSlotSchema, res.data, 'audio/slots (add)'),
            warning: res.warning,
        };
    },

    editSlot: async (slotId: number, payload: SlotPayload): Promise<SlotSaved> => {
        const res = await api.put<{ data: unknown; warning: string | null }>(
            `/api/v1/audio/slots/${slotId}`,
            payload,
        );
        return {
            data: validate(AnnouncementSlotSchema, res.data, 'audio/slots (edit)'),
            warning: res.warning,
        };
    },

    deleteSlot: (slotId: number) => api.delete<{ status: string }>(`/api/v1/audio/slots/${slotId}`),

    /** Record this slot again — the retry, and how a new house voice is applied. */
    voiceSlot: (slotId: number) =>
        api.post<{ status: string }>(`/api/v1/audio/slots/${slotId}/voice`, undefined, {
            // Synthesis and two ffmpeg passes, over the plant's outbound link.
            // The default 20 s deadline is for JSON, and this is not JSON work.
            timeoutMs: 60_000,
        }),

    /** Put a slot through the workshop speakers now, to hear it where it lands. */
    playSlot: (slotId: number) =>
        api.post<{ status: string; message: string }>(`/api/v1/audio/slots/${slotId}/play`),

    /**
     * Attach a recording somebody made themselves, instead of synthesising one.
     *
     * The slot's text stays where it is and becomes a caption: the server marks
     * the row `audio_source: 'upload'` and stops calling it stale, because
     * nothing about the words can date a recording they did not produce.
     */
    uploadSlotAudio: (slotId: number, file: File) =>
        api.upload<{ status: string; message: string }>(
            `/api/v1/audio/slots/${slotId}/audio`,
            file,
            {
                field: 'recording',
                tooLarge: 'Файл завеликий - оберіть запис до 10 МБ',
                timeoutMs: 60_000,
            },
        ),

    /**
     * Hear a sentence in the house voice, at a speed, before it becomes a slot.
     *
     * A Blob and not a URL — the request is a POST, so the browser cannot
     * fetch it from an `<audio src>` on its own. Whoever plays it owns the
     * object URL and has to revoke it.
     *
     * `tempo` is the number showing in the editor, `null` for «як загальний».
     * Null goes on the wire rather than the key being dropped: the server
     * declares it optional, so the two are the same request, and a ternary
     * that sometimes omits a key is a branch no test here can see.
     */
    previewText: (text: string, tempo: number | null): Promise<Blob> =>
        api.postBlob('/api/v1/audio/preview-text', { text, tempo }, { timeoutMs: 60_000 }),

    getVoices: async (): Promise<Voice[]> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/audio/voices');
        return validateList(VoiceSchema, res.data ?? [], 'audio/voices');
    },

    /**
     * Why a preview would not play, in the server's own words.
     *
     * Only ever called after the `<audio>` element has already failed: the
     * element cannot read a 503 body, and «Не налаштовано ключ ElevenLabs» is
     * the difference between a broken button and a setting somebody can fix.
     */
    previewFailure: async (voiceId: string): Promise<string> => {
        try {
            await api.get<unknown>(voicePreviewUrl(voiceId), { timeoutMs: 60_000 });
        } catch (error) {
            return error instanceof Error && error.message
                ? error.message
                : 'Не вдалося озвучити цей голос';
        }
        return 'Браузер не зміг відтворити запис';
    },

    /**
     * Why the gong would not play — `previewFailure`, but for the chime.
     * Same shape for the same reason: the `<audio>` element swallows the 503
     * body, and «Штатного гонга немає в образі» is actionable where a generic
     * «не вдалося» is not.
     */
    gongFailure: async (version: number): Promise<string> => {
        try {
            await api.get<unknown>(gongUrl(version), { timeoutMs: 60_000 });
        } catch (error) {
            return error instanceof Error && error.message
                ? error.message
                : 'Не вдалося відтворити гонг';
        }
        return 'Браузер не зміг відтворити запис';
    },

    getSettings: async (): Promise<AudioSettings> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/audio/settings');
        return validate(AudioSettingsSchema, res.data, 'audio/settings');
    },

    /**
     * All four settings go over in one PUT, so every caller states all four.
     *
     * The server writes what it is given and journals only what moved, which
     * is what lets the voice save itself the moment it is picked without a
     * journal line claiming the sliders changed too.
     */
    updateSettings: (
        voiceId: string | null,
        duckPercent: number,
        announceGain: number,
        speechTempo: number,
    ) =>
        api.put<{ status: string }>('/api/v1/audio/settings', {
            voice_id: voiceId,
            duck_percent: duckPercent,
            announce_gain: announceGain,
            speech_tempo: speechTempo,
        }),

    /**
     * Replace the two-tone chime with one of one's own.
     *
     * PUT and not POST: there is exactly one gong, and uploading a second
     * replaces the first rather than adding to a collection.
     */
    uploadGong: (file: File) =>
        api.upload<{ status: string; message: string }>('/api/v1/audio/gong', file, {
            method: 'PUT',
            field: 'gong',
            tooLarge: 'Файл завеликий - оберіть запис до 10 МБ',
            timeoutMs: 60_000,
        }),

    /** Go back to the ding-dong that ships inside the image. */
    deleteGong: () => api.delete<{ status: string; message: string }>('/api/v1/audio/gong'),
};
