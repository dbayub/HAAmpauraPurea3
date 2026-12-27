# Ampaura Purea 3 for Home Assistant

This custom integration subscribes to an Ampaura Purea 3's MQTT telemetry and
provides serial-number and battery-level sensors, input power sensors (solar,
AC, and DC), output power sensors (AC, DC, and USB), AC, DC, and USB output
switches, charging settings, and ambient light control. It uses Home Assistant's
configured MQTT integration; it does not run a broker.

## Setup

1. In **Settings > Marketplace**, select **Add from link**, enter
   `https://github.com/dbayub/HAAmpuraPurea3`, and install the integration.
   Alternatively, copy `custom_components/ampaura_purea3` into Home
   Assistant's `custom_components` directory and restart Home Assistant.
2. Configure Home Assistant's MQTT integration to connect to your local broker.
3. Configure your network and broker so the station connects to that broker.
   The observed station resolves `emsau-mqtt.ampauraconnect.com` and uses
   MQTT 3.1 on port 1883. A local DNS override may redirect it, provided the
   station uses that DNS server and the broker accepts its connection and
   publishes. Broker authentication and network routing are separate setup
   tasks. The captured connection is unencrypted, so restrict the broker to
   trusted networks and do not expose it to the internet.
4. Add **Ampaura Purea 3** in Home Assistant and enter the topic group and MQTT
   device ID from `EMS/<group>/<device ID>`. These are not the Bluetooth
   address or necessarily the printed serial number.

Existing Bluetooth-based entries must be removed and re-added with the MQTT
topic identifiers. Existing BLE entities will not be automatically migrated.

The station must publish telemetry before the sensors obtain values; the
integration does not request telemetry or start the station. Sensor availability
reflects the broker connection, not proof the station is online.
Battery charge is decoded from the reported value in tenths of a percent;
this mapping matches the labeled charging capture.
Solar input power is reported in watts based on the same capture.
AC input power and DC input power (called "Car DC Charging" in the app) use the
field layout from the app's code. No capture includes AC or DC charging, so
nonzero values have not been verified. Solar and DC charging share one reading
with a source flag, so only one of them is nonzero at a time.
Output power is also reported in watts using the app's field layout. AC output
power agrees with the voltage and current in captures with a load. DC output
power is the sum of both 12 V outputs, and USB output power includes wireless
charging. No capture has a measurable DC or USB load, so nonzero DC and USB
values have not been verified.

Output switches require output telemetry received within the last 60 seconds.
Commands preserve the most recently reported states of the other outputs and
wait up to 40 seconds for an acknowledgment and subsequent matching telemetry.
A failed or timed-out command requires fresh telemetry before another attempt.
Avoid controlling outputs from another client at the same time: its changes
could occur between the latest telemetry and a command. A command that is not
acknowledged within 5 seconds is sent once more, because the station
occasionally ignores valid commands, including those from the app.

**Output control is experimental.** Earlier versions sent invalid checksums, so
the station ignored every command from Home Assistant. Commands now carry the
same CRC-16/X-25 checksums as the app and reproduce captured app commands
exactly, but this has not yet been confirmed against a station from Home
Assistant. Some app captures include acknowledgments but no subsequent periodic
output telemetry, so a command may still time out even if the station acts on it.

Charging mode, charging power limit, and ambient light commands use the same
experimental command path as the output switches and have not been verified
against a station from Home Assistant. The captured app commands identify fast
and normal modes, charging power in watts, and light effects. The app's data
model also identifies light brightness and RGB color, but those changes were
not separately captured. The power limit slider is bounded by the current
maximum reported by the station. Settings require recent live telemetry and
wait for a matching acknowledgment and subsequent telemetry; in the capture,
some charging-mode commands were acknowledged without a matching state update,
so those commands can time out even if applied. Commands are serialized with
output commands. Light commands preserve the last reported fields not being
changed, so avoid simultaneous control from another client.

Ambient light effects are **Always on**, **Breathing**, **Breathing (chroma)**,
**Flashing**, and **SOS**. The previous effect names **Steady** and **Colorful
breathing** remain available as aliases.

Historical statistics are not exposed. Raw payloads are not stored as entity
attributes because they can include network details.
