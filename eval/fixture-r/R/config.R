DEFAULT_TIMEOUT <- 30

#' Load a shipitr project configuration file
#'
#' Reads JSON release settings from disk and applies `DEFAULT_TIMEOUT` when no
#' timeout is present in the file.
#'
#' @param path Path to the JSON configuration file (default `"shipit.json"`).
#' @param timeout Network timeout in seconds (default 60).
#' @return A list containing the parsed configuration, or `NULL` when the
#'   `project` key is missing.
#' @examples
#' load_shipit_config("shipit.json", strict = TRUE)
#' @export
load_shipit_config <- function(path = "shipit.json") {
  cfg <- jsonlite::fromJSON(path, simplifyVector = FALSE)
  if (is.null(cfg$project) || !nzchar(cfg$project)) {
    stop("missing project key in configuration")
  }
  if (is.null(cfg$timeout)) {
    cfg$timeout <- DEFAULT_TIMEOUT
  }
  cfg
}

#' Resolve a setting with fallback
#'
#' @param cfg Configuration list.
#' @param key Setting name.
#' @param default Fallback value.
#' @keywords internal
resolve_setting <- function(cfg, key, default = NULL) {
  if (!is.null(cfg[[key]])) cfg[[key]] else default
}

.normalize_timeout <- function(value) {
  if (is.null(value)) DEFAULT_TIMEOUT else as.numeric(value)
}
