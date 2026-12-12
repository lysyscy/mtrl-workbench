"""React styles and appearance cards read the shared theme roles (re-export from `app.core.ui_theme`)."""

from app.core.ui_theme import (
    REACT_GEOMETRY as REACT_GEOMETRY,
    REACT_THEME_SPEC as REACT_THEME_SPEC,
    render_react_theme as render_react_theme,
    theme_choices as theme_choices,
    theme_name as theme_name,
    theme_variables as theme_variables,
)

__all__ = ["render_react_theme", "theme_choices", "theme_name"]
