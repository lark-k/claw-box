# ADR 0036 · One signed OTA manifest per version

OTA format 3 signs one immutable manifest for each software version. The manifest identifies the release and its four versioned artifacts, with hardware and state compatibility metadata. The publisher stores it beside the artifacts in the versioned Release. The fixed pilot and stable feeds serve the exact same signed bytes when offering that version. The protected HTTPS feed configuration identifies the channel.

Publish and verify the artifacts and manifest under the versioned Release before changing a feed. A feed can advance to a higher version or repeat the exact current manifest. The publisher verifies existing format 2 feeds during cutover and uses their signed release versions as the publication floor. Freshly provisioned format 3 clients start with their installed releases as the minimum and remember the highest accepted release and manifest digest per channel.

Format 2 used a publication sequence to order reissued manifests for the same software version and a UTC expiry to limit how long a stale, signed manifest remained usable. Format 3 eliminates reissuance and time-based expiry. A fresh installation can still receive a signed version older than the current offering if the configured HTTPS feed serves stale content. Provision fresh and reset devices with the qualified release, and correct stale or cached channel responses at the publisher.

The Windows app and the box OTA control program require format 3. There are no deployed devices to migrate. Deploy both as part of first-time provisioning before qualifying the new pilot.
