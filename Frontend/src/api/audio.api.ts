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
    has_audio: z.boolean(),
    /** Recorded from wording, or in a voice, that no longer applies. */
    stale: z.boolean(),
    voice_id: z.string().nullable(),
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
 * A relative path, and not a Blob, for two reasons that both matter here. It
 * is the same trick `workerPhotoUrl` uses — a cross-origin request sends no
 * cookie, and in development the API is a different origin — and the CSP in
 * `nginx-ssl.conf` has no `media-src`, so media falls back to
 * `default-src 'self'`: an object URL from `createObjectURL` would be refused
 * by the browser the moment the plant moves to HTTPS.
 *
 * No cache-buster, unlike the photographs: that route is cached hard on
 * purpose and this one answers `no-store`, because the whole point of the
 * button is to hear what is stored right now rather than the recording it
 * replaced a moment ago.
 */
export function slotAudioUrl(slotId: number): string {
    return `/api/v1/audio/slots/${slotId}/audio`;
}

/**
 * One fixed sentence in one voice, for auditioning it at this desk.
 *
 * A path and not a blob, for the same reason as `slotAudioUrl`: the CSP has no
 * `media-src`, so media falls back to `default-src 'self'` and an object URL
 * from `createObjectURL` is refused outright. The consequence is that a refusal
 * arrives as a media error with no words in it — `VoicePicker` re-asks for the
 * same URL through the API client to learn what the server actually said.
 *
 * Cached hard by the server once the clip exists, unlike a slot recording:
 * these bytes never change, because the sentence never does.
 */
export function voicePreviewUrl(voiceId: string): string {
    return `/api/v1/audio/voices/${encodeURIComponent(voiceId)}/preview`;
}

export const audioApi = {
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

    getSettings: async (): Promise<AudioSettings> => {
        const res = await api.get<{ status: string; data: unknown }>('/api/v1/audio/settings');
        return validate(AudioSettingsSchema, res.data, 'audio/settings');
    },

    /**
     * All three settings go over in one PUT, so every caller states all three.
     *
     * The server writes what it is given and journals only what moved, which
     * is what lets the voice save itself the moment it is picked without a
     * journal line claiming the sliders changed too.
     */
    updateSettings: (voiceId: string | null, duckPercent: number, announceGain: number) =>
        api.put<{ status: string }>('/api/v1/audio/settings', {
            voice_id: voiceId,
            duck_percent: duckPercent,
            announce_gain: announceGain,
        }),
};
