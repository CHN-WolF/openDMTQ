<?php
/*
 * /opendmtq/metrics: the server's figures for an outside monitor (Prometheus, or anything that reads its text format;
 * docs/monitoring.md). Who may read them is METRICS_FROM's (this PC, this PC and the local network, or an API token that reads
 * figures); while METRICS is off the address answers 404. The work is OdqMetrics::scrape()'s
 * (server/game/src/data/metrics.php): the counters of every Apache process folded, the parts' versions and uptime, and on
 * one PC the admin service's figures with them.
 */

require_once __DIR__ . '/../game/src/data/metrics.php';

// The scrape is a request like any other: its own statements are counted too.
OdqMetrics::begin();
$server = $_SERVER;
// Apache keeps the Authorization header out of the variables it hands PHP: the headers themselves have it.
if (!isset($server['HTTP_AUTHORIZATION']) && function_exists('getallheaders')) {
    foreach (getallheaders() as $name => $value) {
        if (strcasecmp((string)$name, 'Authorization') === 0) {
            $server['HTTP_AUTHORIZATION'] = (string)$value;
        }
    }
}
[$status, $headers, $body] = OdqMetrics::scrape($server);
http_response_code($status);
foreach ($headers as $header) {
    header($header);
}
// A HEAD asks for the headers alone.
if (($_SERVER['REQUEST_METHOD'] ?? 'GET') !== 'HEAD') {
    echo $body;
}
