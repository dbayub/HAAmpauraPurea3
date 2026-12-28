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
   MQTT 3.1 on port 1883 with username `novaems` and password `novastar`. A local DNS override
   may redirect it, provided the station uses that DNS server and the broker
   accepts its connection and publishes. Broker authentication and network
   routing are separate setup tasks. The connection is unencrypted, so restrict the broker to
   trusted networks and do not expose it to the internet.
4. Add **Ampaura Purea 3** in Home Assistant and enter the topic group and MQTT
   device ID from `EMS/<group>/<device ID>`. The device ID should be in the format
   `XXXXXA500YYYYYY`, where the unit name is in the format `AMPXXXXXYYYYYY`.


The station must publish telemetry before the sensors obtain values; the
integration does not request telemetry or start the station. Sensor availability
reflects the broker connection, not proof the station is online.
Battery charge is decoded from the reported value in tenths of a percent;
this mapping matches the labeled charging capture.
Solar input power is reported in watts based on the same capture.
AC input power and DC input power (called "Car DC Charging" in the app) use the
field layout from the app's code. Solar and DC charging share one reading
with a source flag, so only one of them is nonzero at a time.
Output power is also reported in watts using the app's field layout. AC output
power agrees with the voltage and current in captures with a load. DC output
power is the sum of both 12 V outputs, and USB output power includes wireless
charging.

Output switches require output telemetry received within the last 60 seconds.
Commands preserve the most recently reported states of the other outputs and
wait up to 40 seconds for an acknowledgment and subsequent matching telemetry.
A failed or timed-out command requires fresh telemetry before another attempt.
Avoid controlling outputs from another client at the same time: its changes
could occur between the latest telemetry and a command. A command that is not
acknowledged within 5 seconds is sent once more, because the station
occasionally ignores valid commands, including those from the app.

The power limit slider is bounded by the current
maximum reported by the station. Settings require recent live telemetry and
wait for a matching acknowledgment and subsequent telemetry; in the capture,
some charging-mode commands were acknowledged without a matching state update,
so those commands can time out even if applied. Commands are serialized with
output commands. Light commands preserve the last reported fields not being
changed, so avoid simultaneous control from another client.

Ambient light effects are **Always on**, **Breathing**, **Breathing (chroma)**,
**Flashing**, and **SOS**.

Historical statistics are not exposed but are kept in HA. Raw payloads are not
stored as entity attributes because they can include network details.
