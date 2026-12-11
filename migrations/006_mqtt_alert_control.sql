-- AGRI-AI v0.11.0 additive migration: requires 001-005 already installed.

-- Always back up PostgreSQL first. Idempotent CREATE IF NOT EXISTS.

-- Existing greenhouses, users, telemetry, daily averages and MQTT keys stay untouched.

BEGIN;


CREATE TABLE IF NOT EXISTS actuators (
	id SERIAL NOT NULL, 
	greenhouse_id INTEGER NOT NULL, 
	device_id INTEGER NOT NULL, 
	actuator_key VARCHAR(60) NOT NULL, 
	label VARCHAR(120) NOT NULL, 
	kind VARCHAR(20) NOT NULL, 
	authorized BOOLEAN NOT NULL, 
	mode VARCHAR(10) NOT NULL, 
	requested_state VARCHAR(10), 
	reported_state VARCHAR(10), 
	reported_at TIMESTAMP WITH TIME ZONE, 
	max_runtime_seconds INTEGER NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_device_actuator_key UNIQUE (device_id, actuator_key), 
	FOREIGN KEY(greenhouse_id) REFERENCES greenhouses (id) ON DELETE CASCADE, 
	FOREIGN KEY(device_id) REFERENCES iot_devices (id) ON DELETE CASCADE
);


CREATE TABLE IF NOT EXISTS alerts_v11 (
	id SERIAL NOT NULL, 
	greenhouse_id INTEGER NOT NULL, 
	zone_id VARCHAR(80), 
	plot_id VARCHAR(80), 
	device_id INTEGER, 
	metric VARCHAR(60) NOT NULL, 
	fingerprint VARCHAR(255) NOT NULL, 
	severity VARCHAR(12) NOT NULL, 
	value FLOAT, 
	threshold FLOAT, 
	message VARCHAR(500) NOT NULL, 
	source VARCHAR(12) NOT NULL, 
	lifecycle VARCHAR(16) NOT NULL, 
	first_seen_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	last_seen_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	occurrences INTEGER NOT NULL, 
	recovery_streak INTEGER NOT NULL, 
	acknowledged_at TIMESTAMP WITH TIME ZONE, 
	acknowledged_by INTEGER, 
	resolved_at TIMESTAMP WITH TIME ZONE, 
	read_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (id), 
	FOREIGN KEY(greenhouse_id) REFERENCES greenhouses (id) ON DELETE CASCADE, 
	FOREIGN KEY(device_id) REFERENCES iot_devices (id) ON DELETE SET NULL, 
	FOREIGN KEY(acknowledged_by) REFERENCES users (id)
);


CREATE TABLE IF NOT EXISTS mqtt_events (
	id SERIAL NOT NULL, 
	greenhouse_id INTEGER NOT NULL, 
	device_id INTEGER, 
	timestamp TIMESTAMP WITH TIME ZONE NOT NULL, 
	direction VARCHAR(2) NOT NULL, 
	topic VARCHAR(255) NOT NULL, 
	event_type VARCHAR(30) NOT NULL, 
	qos INTEGER NOT NULL, 
	message_id VARCHAR(100), 
	source VARCHAR(12) NOT NULL, 
	processing_status VARCHAR(32) NOT NULL, 
	payload JSON, 
	error VARCHAR(255), 
	PRIMARY KEY (id), 
	FOREIGN KEY(greenhouse_id) REFERENCES greenhouses (id) ON DELETE CASCADE, 
	FOREIGN KEY(device_id) REFERENCES iot_devices (id) ON DELETE CASCADE
);


CREATE TABLE IF NOT EXISTS mqtt_simulator_configs (
	device_id INTEGER NOT NULL, 
	enabled BOOLEAN NOT NULL, 
	scenario VARCHAR(20) NOT NULL, 
	interval_seconds INTEGER NOT NULL, 
	zones INTEGER NOT NULL, 
	plots_per_zone INTEGER NOT NULL, 
	ranges JSON NOT NULL, 
	ack_delay_seconds FLOAT NOT NULL, 
	fail_commands BOOLEAN NOT NULL, 
	last_sent_at TIMESTAMP WITH TIME ZONE, 
	trigger_count INTEGER NOT NULL, 
	PRIMARY KEY (device_id), 
	FOREIGN KEY(device_id) REFERENCES iot_devices (id) ON DELETE CASCADE
);


CREATE TABLE IF NOT EXISTS automation_rules (
	id SERIAL NOT NULL, 
	greenhouse_id INTEGER NOT NULL, 
	actuator_id INTEGER NOT NULL, 
	metric VARCHAR(60) NOT NULL, 
	on_above BOOLEAN NOT NULL, 
	trigger_value FLOAT NOT NULL, 
	recovery_value FLOAT NOT NULL, 
	enabled BOOLEAN NOT NULL, 
	min_interval_seconds INTEGER NOT NULL, 
	last_command_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (id), 
	FOREIGN KEY(greenhouse_id) REFERENCES greenhouses (id) ON DELETE CASCADE, 
	UNIQUE (actuator_id), 
	FOREIGN KEY(actuator_id) REFERENCES actuators (id) ON DELETE CASCADE
);


CREATE TABLE IF NOT EXISTS device_commands (
	id VARCHAR(36) NOT NULL, 
	greenhouse_id INTEGER NOT NULL, 
	actuator_id INTEGER NOT NULL, 
	device_id INTEGER NOT NULL, 
	action VARCHAR(10) NOT NULL, 
	status VARCHAR(12) NOT NULL, 
	source VARCHAR(15) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	published_at TIMESTAMP WITH TIME ZONE, 
	acknowledged_at TIMESTAMP WITH TIME ZONE, 
	resolved_at TIMESTAMP WITH TIME ZONE, 
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	error VARCHAR(255), 
	PRIMARY KEY (id), 
	FOREIGN KEY(greenhouse_id) REFERENCES greenhouses (id) ON DELETE CASCADE, 
	FOREIGN KEY(actuator_id) REFERENCES actuators (id) ON DELETE CASCADE, 
	FOREIGN KEY(device_id) REFERENCES iot_devices (id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS ix_actuators_device_id ON actuators (device_id);

CREATE INDEX IF NOT EXISTS ix_actuators_greenhouse_id ON actuators (greenhouse_id);

CREATE INDEX IF NOT EXISTS ix_alert_gh_fingerprint_lifecycle ON alerts_v11 (greenhouse_id, fingerprint, lifecycle);

CREATE INDEX IF NOT EXISTS ix_alerts_v11_greenhouse_id ON alerts_v11 (greenhouse_id);

CREATE INDEX IF NOT EXISTS ix_mqtt_events_greenhouse_id ON mqtt_events (greenhouse_id);

CREATE INDEX IF NOT EXISTS ix_mqtt_events_timestamp ON mqtt_events (timestamp);

CREATE INDEX IF NOT EXISTS ix_automation_rules_greenhouse_id ON automation_rules (greenhouse_id);

CREATE INDEX IF NOT EXISTS ix_device_commands_actuator_id ON device_commands (actuator_id);

CREATE INDEX IF NOT EXISTS ix_device_commands_device_id ON device_commands (device_id);

CREATE INDEX IF NOT EXISTS ix_device_commands_greenhouse_id ON device_commands (greenhouse_id);

CREATE INDEX IF NOT EXISTS ix_device_commands_status ON device_commands (status);

COMMIT;
