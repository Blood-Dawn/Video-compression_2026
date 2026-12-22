/*
 * Publishes the build edition the server rendered into <meta> tags, so the
 * page needs no inline <script> (CSP script-src 'self').
 */
window.SVCS_EDITION = document.querySelector('meta[name="svcs-edition"]').content;
window.SVCS_SERVER_FEATURES = document.querySelector('meta[name="svcs-server-features"]').content === 'true';
