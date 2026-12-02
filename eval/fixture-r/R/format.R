#' Sort release records for display
#'
#' Orders release records alphabetically by their `name` field.
#'
#' @param releases A list of release lists, each with `name` and `date` fields.
#' @return A list of release records ordered alphabetically by `name`.
#' @seealso [load_shipit_config()]
#' @export
sort_releases <- function(releases) {
  names_vec <- vapply(releases, \(r) if (is.null(r$name)) "" else r$name, character(1))
  releases[order(names_vec)]
}

#' Format a single release record
#'
#' @param release A release list containing `name` and `date`.
#' @param output Output format: `"table"` (default) or `"json"`.
#' @return A length-1 character string formatted as a table row or JSON object.
#' @export
format_release <- function(release, output = c("table", "json")) {
  output <- match.arg(output)
  if (identical(output, "json")) {
    return(jsonlite::toJSON(release, auto_unbox = TRUE))
  }
  sprintf("%s\t%s", release$name, release$date)
}

#' Format method for shipit_release objects
#'
#' @param x A `shipit_release` object.
#' @param ... Additional arguments passed to [format_release()].
#' @exportS3Method base::format
format.shipit_release <- function(x, ...) {
  format_release(x, ...)
}
