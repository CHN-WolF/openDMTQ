<?php
/*
 * A request of the game as the metrics see one (tests/metrics/run.sh, at /DMQ/rpc): it begins as the game's front door
 * will, makes one call of the game's batch and one save, reads the database once through the data layer, and answers.
 */

require '/r/server/game/src/data/metrics.php';

OdqMetrics::begin();
// One call and one save each request: their counts must be the requests' exactly.
OdqMetrics::game('save', 'ok', 0.003);
OdqMetrics::save('stored');
// One statement through the data layer (its observer counts it), on the run's SQLite file.
OdqDb::main()->value('SELECT 1');
header('Content-Type: application/json');
echo "{\"ok\":true}\n";
