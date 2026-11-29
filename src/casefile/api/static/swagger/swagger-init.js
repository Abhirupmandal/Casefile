/* CASEFILE — Swagger UI initializer.
 *
 * Kept as an external file (not an inline <script>) so the application's
 * Content-Security-Policy can remain `script-src 'self'` with no exceptions.
 * The UI itself is vendored next to this file; see README.md in this folder.
 */
(function () {
  "use strict";

  window.addEventListener("load", function () {
    window.ui = SwaggerUIBundle({
      url: "/openapi.json",
      dom_id: "#swagger-ui",
      deepLinking: true,
      displayRequestDuration: true,
      filter: true,
      presets: [SwaggerUIBundle.presets.apis],
      layout: "BaseLayout"
    });
  });
})();
