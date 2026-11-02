import { foremanApi } from '@/api/foreman.api';
import { foremanKeys } from '@/api/queryKeys';
import NewPhoneRequests from '@/features/auth/NewPhoneRequests';
import { useForemanDeviceRequestsQuery } from '@/features/foreman/api/foremanQueries';

/**
 * «Нові телефони» on the foreman's panel («СК-30»). Above the tabs because a
 * person is standing at a table waiting for the answer, whichever tab is open.
 *
 * Questions only, never the phones themselves: `GET /foreman/device-requests`
 * answers the holder's own people, by `reaches()`, the rank and the stealth mask.
 * The list of phones is `MANAGE_DEVICES`, and this panel does not ask for it.
 *
 * A failed read draws nothing: the next one comes in 30 s, and the shift's own
 * screen is not the place to report a side question's Wi-Fi.
 */
export default function ForemanNewPhones() {
    const { data: requests } = useForemanDeviceRequestsQuery();
    if (!requests || requests.length === 0) return null;

    return (
        <NewPhoneRequests
            requests={requests}
            answerFn={foremanApi.answerDeviceRequest}
            queryKey={foremanKeys.deviceRequests()}
        />
    );
}
