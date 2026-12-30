"""Builds the three Kibana dashboards from code and imports them. Safe to run again (it replaces them).

  customer space:  Crime forecast (read-only account "customer")
  team space:      Usage of the app, Model health

Run:  app/backend/.venv/bin/python infra/dashboards.py          The result is also saved in infra/kibana/*.ndjson
"""
import json
import os
import sys
import time

import httpx

from setup import HERE, env

KIBANA = "http://127.0.0.1:5601"
# Night colours, the same idea as the app: street light for the model, brighter = more crimes (checked for colour blindness on dark)
MODEL, WEEK, THIRD, ACTUAL, RED = "#e76624", "#338ced", "#00a888", "#a9bdd1", "#dc3c3d"
RAMP = ["#24405f", "#4d4a55", "#7d5a3c", "#b87a33", "#e8993a", "#ffbd5c", "#ffe6b0"]
RECORDS = "___records___"


# ---------------------------------------------------------------- Lens building blocks

def fmt(decimals, percent=False):
    return {"format": {"id": "percent" if percent else "number", "params": {"decimals": decimals}}}


def metric(op, field, label, decimals=2, percent=False, where=None, **params):
    c = {"label": label, "customLabel": True, "dataType": "number", "operationType": op, "sourceField": field, "isBucketed": False, "scale": "ratio",
         "params": {**fmt(decimals, percent), **params}}
    if where:
        c["filter"] = {"query": where, "language": "kuery"}
    return c


def count(label="Events", where=None):
    return metric("count", RECORDS, label, 0, where=where)


def last(field, label, decimals=2, percent=False, where=None, sort="date"):
    return metric("last_value", field, label, decimals, percent, where or f"{field}: *", sortField=sort, showArrayValues=False)


def by_time(field, interval="1d", label=" "):
    return {"label": label, "customLabel": True, "dataType": "date", "operationType": "date_histogram", "sourceField": field, "isBucketed": True, "scale": "interval",
            "params": {"interval": interval, "includeEmptyRows": False, "dropPartials": False}}


def by_terms(field, label, size=10, order=None, direction="desc", kind="string"):
    return {"label": label, "customLabel": True, "dataType": kind, "operationType": "terms", "sourceField": field, "isBucketed": True, "scale": "ordinal",
            "params": {"size": size, "orderBy": {"type": "column", "columnId": order} if order else {"type": "alphabetical", "fallback": False},
                       "orderDirection": direction if order else "asc", "otherBucket": False, "missingBucket": False, "parentFormat": {"id": "terms"}}}


def by_filters(label, filters):
    return {"label": label, "customLabel": True, "dataType": "string", "operationType": "filters", "isBucketed": True, "scale": "ordinal",
            "params": {"filters": [{"label": x, "input": {"query": q, "language": "kuery"}} for x, q in filters]}}


class Builder:
    def __init__(self, space):
        self.space, self.objects, self.views = space, [], {}

    def view(self, index, time_field=None):
        vid = f"{index}-{self.space}"
        if vid not in self.views:
            self.views[vid] = True
            self.objects.append({"type": "index-pattern", "id": vid, "attributes": {"title": index, "name": index, **({"timeFieldName": time_field} if time_field else {})},
                                 "references": []})
        return vid

    def lens(self, key, title, view, vis_type, vis, layers, query="", description=""):
        oid = f"cc-{self.space}-{key}"
        state = {"visualization": vis, "query": {"query": query, "language": "kuery"}, "filters": [], "internalReferences": [], "adHocDataViews": {},
                 "datasourceStates": {"formBased": {"layers": {lid: {"columns": cols, "columnOrder": [c for c in cols if cols[c]["isBucketed"]] + [c for c in cols if not cols[c]["isBucketed"]],
                                                                    "incompleteColumns": {}, "sampling": 1} for lid, cols in layers.items()}}}}
        self.objects.append({"type": "lens", "id": oid, "attributes": {"title": title, "description": description, "visualizationType": vis_type, "state": state},
                             "references": [{"type": "index-pattern", "id": view, "name": f"indexpattern-datasource-layer-{lid}"} for lid in layers]})
        return ("lens", oid, title)

    def tile(self, key, title, view, column, query="", subtitle="", color=None):
        return self.lens(key, title, view, "lnsMetric", {"layerId": "l1", "layerType": "data", "metricAccessor": "m", "subtitle": subtitle, **({"color": color} if color else {})},
                         {"l1": {"m": column}}, query)

    def xy(self, key, title, view, x, ys, kind="line", split=None, colors=(), y_title="", x_title="", query="", limit=None, legend=True, labels=False, description=""):
        cols = {"x": x, **({"s": split} if split else {}), **{f"y{i}": y for i, y in enumerate(ys)}}
        ids = [f"y{i}" for i in range(len(ys))]
        layer = {"layerId": "l1", "layerType": "data", "seriesType": kind, "position": "top", "showGridlines": False, "xAccessor": "x", "accessors": ids,
                 "yConfig": [{"forAccessor": i, "color": c} for i, c in zip(ids, colors)], **({"splitAccessor": "s"} if split else {})}
        vis = {"legend": {"isVisible": legend, "position": "top", "showSingleSeries": False}, "valueLabels": "show" if labels else "hide", "fittingFunction": "None", "preferredSeriesType": kind,
               "axisTitlesVisibilitySettings": {"x": bool(x_title), "yLeft": bool(y_title), "yRight": False}, "xTitle": x_title, "yTitle": y_title,
               "tickLabelsVisibilitySettings": {"x": True, "yLeft": True, "yRight": True}, "gridlinesVisibilitySettings": {"x": False, "yLeft": True, "yRight": False}, "layers": [layer]}
        layers = {"l1": cols}
        if limit:
            layers["l2"] = {"r": {"label": limit[1], "customLabel": True, "dataType": "number", "operationType": "static_value", "isBucketed": False, "isStaticValue": True, "scale": "ratio",
                                  "params": {"value": str(limit[0])}, "references": []}}
            vis["layers"].append({"layerId": "l2", "layerType": "referenceLine", "accessors": ["r"],
                                  "yConfig": [{"forAccessor": "r", "axisMode": "left", "color": RED, "lineStyle": "dashed", "lineWidth": 2, "textVisibility": True, "iconPosition": "auto"}]})
        return self.lens(key, title, view, "lnsXY", vis, layers, query, description)

    def table(self, key, title, view, columns, query="", largest=None):
        return self.lens(key, title, view, "lnsDatatable", {"layerId": "l1", "layerType": "data", "columns": [{"columnId": c} for c in columns],
                         **({"sorting": {"columnId": largest, "direction": "desc"}} if largest else {})}, {"l1": columns}, query)

    def heatmap(self, key, title, view, x, y, value, query=""):
        stops = [{"color": c, "stop": round(100 * (i + 1) / len(RAMP))} for i, c in enumerate(RAMP)]
        starts = [{"color": c, "stop": round(100 * i / len(RAMP))} for i, c in enumerate(RAMP)]
        vis = {"shape": "heatmap", "layerId": "l1", "layerType": "data", "xAccessor": "x", "yAccessor": "y", "valueAccessor": "v",
               "legend": {"isVisible": True, "position": "right", "type": "heatmap_legend"},
               "gridConfig": {"type": "heatmap_grid", "isCellLabelVisible": False, "isYAxisLabelVisible": True, "isXAxisLabelVisible": True, "isYAxisTitleVisible": False, "isXAxisTitleVisible": True},
               "palette": {"type": "palette", "name": "custom", "accessor": "v", "params": {"name": "custom", "reverse": False, "rangeType": "percent", "rangeMin": 0, "rangeMax": 100,
                           "progression": "fixed", "steps": 7, "continuity": "above", "stops": stops, "colorStops": starts}}}
        return self.lens(key, title, view, "lnsHeatmap", vis, {"l1": {"x": x, "y": y, "v": value}}, query)

    def text(self, key, markdown):
        oid = f"cc-{self.space}-{key}"
        self.objects.append({"type": "visualization", "id": oid, "references": [], "attributes": {"title": key, "description": "", "uiStateJSON": "{}", "version": 1,
                             "kibanaSavedObjectMeta": {"searchSourceJSON": json.dumps({"query": {"query": "", "language": "kuery"}, "filter": []})},
                             "visState": json.dumps({"title": key, "type": "markdown", "aggs": [], "params": {"markdown": markdown, "fontSize": 12, "openLinksInNewTab": False}})}})
        return ("visualization", oid, "")

    def map(self, key, title, query, label):
        """Areas coloured by the average predicted crimes per day (boundaries from cc-areas joined with cc-predictions)."""
        oid, areas, preds = f"cc-{self.space}-{key}", self.view("cc-areas"), self.view("cc-predictions", "date")
        static = lambda kind, **o: {"type": "STATIC", "options": o}
        fill = {"type": "DYNAMIC", "options": {"type": "ORDINAL", "useCustomColorRamp": True, "colorCategory": "palette_0",
                "customColorRamp": [{"stop": s, "color": c} for s, c in zip((0, 3, 6, 10, 14, 18, 23), RAMP)],
                "field": {"name": "__kbnjoin__avg_of_predicted__j1", "origin": "join"}, "fieldMetaOptions": {"isEnabled": True, "sigma": 3}}}
        layers = [{"id": "base", "type": "EMS_VECTOR_TILE", "label": "Streets", "visible": True, "alpha": 0.6, "minZoom": 0, "maxZoom": 24, "style": {"type": "EMS_VECTOR_TILE", "color": ""},
                   "sourceDescriptor": {"type": "EMS_TMS", "isAutoSelect": True, "lightModeDefault": "road_map_desaturated"}, "includeInFitToBounds": True},
                  {"id": "areas", "type": "GEOJSON_VECTOR", "label": label, "visible": True, "alpha": 0.85, "minZoom": 0, "maxZoom": 24, "includeInFitToBounds": True, "query": {"query": "", "language": "kuery"},
                   "sourceDescriptor": {"id": "s1", "type": "ES_SEARCH", "geoField": "boundary", "scalingType": "LIMIT", "filterByMapBounds": False, "applyGlobalQuery": False, "applyGlobalTime": False,
                                        "applyForceRefresh": True, "tooltipProperties": ["area_name"], "sortField": "", "sortOrder": "desc", "topHitsSplitField": "", "topHitsSize": 1, "indexPatternRefName": "layer_1_source_index_pattern"},
                   "style": {"type": "VECTOR", "isTimeAware": True, "properties": {"icon": static("icon", value="marker"), "fillColor": fill, "lineColor": static("c", color="#0a1a2c"), "lineWidth": static("w", size=1),
                             "iconSize": static("s", size=6), "iconOrientation": static("o", orientation=0), "labelText": static("l", value=""), "symbolizeAs": {"options": {"value": "circle"}}}},
                   "joins": [{"leftField": "area", "right": {"type": "ES_TERM_SOURCE", "id": "j1", "term": "area", "size": 100, "metrics": [{"type": "avg", "field": "predicted", "label": label}],
                              "whereQuery": {"query": query, "language": "kuery"}, "applyGlobalQuery": True, "applyGlobalTime": True, "applyForceRefresh": True, "indexPatternRefName": "layer_1_join_0_index_pattern"}}]}]
        self.objects.append({"type": "map", "id": oid, "attributes": {"title": title, "description": "", "layerListJSON": json.dumps(layers), "uiStateJSON": json.dumps({"isLayerTOCOpen": True, "openTOCDetails": ["areas"]}),
                             "mapStateJSON": json.dumps({"zoom": 9.2, "center": {"lon": -87.42, "lat": 41.835}, "timeFilters": {"from": "now-60d", "to": "now+45d"}, "query": {"query": "", "language": "kuery"}, "filters": [],
                                                         "settings": {"autoFitToDataBounds": False, "disableTooltipControl": False, "hideToolbarOverlay": False}})},
                             "references": [{"type": "index-pattern", "id": areas, "name": "layer_1_source_index_pattern"}, {"type": "index-pattern", "id": preds, "name": "layer_1_join_0_index_pattern"}]})
        return ("map", oid, title)

    def dashboard(self, oid, title, description, rows, time_from, time_to, refresh_ms, controls=()):
        """rows: list of (height, [(panel, width, extra)]) on Kibana's 48-column grid."""
        panels, refs, y = [], [], 0
        for height, items in rows:
            x = 0
            for (kind, ref, _), width, extra in items:
                i = f"p{len(panels)}"
                panels.append({"type": kind, "panelIndex": i, "gridData": {"x": x, "y": y, "w": width, "h": height, "i": i}, "embeddableConfig": {"enhancements": {}, **extra}, "panelRefName": f"panel_{i}"})
                refs.append({"type": kind, "id": ref, "name": f"{i}:panel_{i}"})
                x += width
            y += height
        ctl = {}
        for n, (field, label, view) in enumerate(controls):
            ctl[f"c{n}"] = {"type": "optionsListControl", "order": n, "grow": False, "width": "medium", "explicitInput": {"id": f"c{n}", "fieldName": field, "title": label, "dataViewRefName": f"controlGroup_c{n}:optionsListDataView"}}
            refs.append({"type": "index-pattern", "id": view, "name": f"controlGroup_c{n}:optionsListDataView"})
        attributes = {"title": title, "description": description, "panelsJSON": json.dumps(panels), "optionsJSON": json.dumps({"useMargins": True, "syncColors": False, "syncCursor": True, "syncTooltips": False, "hidePanelTitles": False}),
                      "timeRestore": True, "timeFrom": time_from, "timeTo": time_to, "refreshInterval": {"pause": False, "value": refresh_ms}, "version": 3,
                      "kibanaSavedObjectMeta": {"searchSourceJSON": json.dumps({"query": {"query": "", "language": "kuery"}, "filter": []})}}
        if ctl:
            attributes["controlGroupInput"] = {"chainingSystem": "HIERARCHICAL", "controlStyle": "oneLine", "showApplySelections": False, "panelsJSON": json.dumps(ctl),
                                               "ignoreParentSettingsJSON": json.dumps({"ignoreFilters": False, "ignoreQuery": False, "ignoreTimerange": False, "ignoreValidations": False})}
        self.objects.append({"type": "dashboard", "id": oid, "attributes": attributes, "references": refs})

    def ndjson(self):
        # Written in the current format: without a version Kibana would run every old migration on them
        versions = {"lens": "8.9.0", "map": "8.4.0", "dashboard": "8.9.0", "visualization": "8.5.0", "index-pattern": "8.0.0"}
        return "\n".join(json.dumps({**o, "coreMigrationVersion": "8.8.0", "typeMigrationVersion": versions[o["type"]]}) for o in self.objects) + "\n"


# ---------------------------------------------------------------- the dashboards

def customer():
    b = Builder("customer")
    pred, crimes, year = b.view("cc-predictions", "date"), b.view("cc-crimes", "date"), b.view("cc-error-per-year")
    next_day = "kind: next_day"
    notice = b.text("notice", "**Analysis tool, not a patrol order.** The forecast is built on *reported* crime. Areas with more police presence record more crimes, so sending more patrols because of this map "
                    "can raise the next forecast for the same area. The Chicago portal publishes crimes 7 to 10 days late: the actual line stops there, and the forecast continues.")
    rows = [
        (4, [(notice, 48, {"hidePanelTitles": True})]),
        (18, [(b.map("map", "Forecast hotspots: average crimes per day in the coming month", "kind: saved and date >= now/d", "Predicted crimes per day"), 24, {}),
              (b.xy("line", "Crimes per area and day: actual, one day ahead, and forecast", pred, by_time("date"),
                    [metric("average", "actual", "Actual", 1, where=next_day), metric("average", "predicted", "Model, one day ahead", 1, where=next_day), metric("average", "predicted", "Forecast", 1, where="kind: saved and not actual: *")],
                    colors=(ACTUAL, MODEL, THIRD), y_title="Crimes per area"), 24, {})]),
        (16, [(b.xy("top", "Areas with the most predicted crimes, coming month", pred, by_terms("area_name", "Area", 10, "y0"), [metric("average", "predicted", "Predicted crimes per day", 1)], "bar_horizontal",
                    colors=(MODEL,), query="kind: saved and date >= now/d", legend=False, labels=True), 24, {}),
              (b.xy("areaerror", "Areas with the largest average error, last 60 days", pred, by_terms("area_name", "Area", 10, "y0"), [metric("average", "abs_error", "Average error (crimes per day)", 2)], "bar_horizontal",
                    colors=(MODEL,), query=next_day, legend=False, labels=True), 24, {})]),
        (15, [(b.heatmap("heat", "When crimes happen: hour and weekday, last 12 months", crimes, by_terms("hour_label", "Hour of the day", 24), by_terms("weekday", "Weekday", 7), count("Crimes")), 24,
               {"timeRange": {"from": "now-1y", "to": "now"}}),
              (b.xy("year", "Error per test year (week 2, scikit-learn)", year, by_terms("test_year", "Test year", 10),
                    [metric("average", "mae", "Random Forest", 2, where='model: "Random Forest"'), metric("average", "mae", "Same day last week", 2, where="model: Baseline"), metric("average", "mae", "GBT", 2, where="model: GBT")],
                    colors=(MODEL, WEEK, THIRD), y_title="MAE (crimes per area per day)", query='run: "Week 2, scikit-learn"'), 24, {})]),
    ]
    b.dashboard("cc-customer", "Crime forecast", "Analysis of crimes and forecasts. Read-only account, to demonstrate access rights", rows, "now-60d", "now+31d", 60000, [("area_name", "Community area", pred)])
    return b


def team():
    b = Builder("default")
    usage, app = b.view("cc-usage", "@timestamp"), b.view("cc-applog", "@timestamp")
    pred, metrics = b.view("cc-predictions", "date"), b.view("cc-model-metrics", "date")
    req = "kind: request"
    note = b.text("usage-note", "Accounts are numbers, never names. Test traffic made by `tools/demo_traffic.py` is marked **synthetic: true**; use the filter above to hide it.")
    rows = [
        (4, [(note, 48, {"hidePanelTitles": True})]),
        (7, [(b.tile("u-orgs", "Active organizations", usage, metric("unique_count", "org", "Organizations", 0)), 12, {}), (b.tile("u-acc", "Active accounts", usage, metric("unique_count", "account_id", "Accounts", 0)), 12, {}),
             (b.tile("u-events", "Actions in the app", usage, count("Actions")), 12, {}), (b.tile("u-err", "Failed requests (server errors)", app, count("Server errors", "status >= 500"), req), 12, {})]),
        (14, [(b.xy("u-time", "Actions over time, by organization", usage, by_time("@timestamp", "auto"), [count("Actions")], "bar_stacked", split=by_terms("org", "Organization", 5, "y0"), y_title="Actions"), 48, {})]),
        (15, [(b.xy("u-feat", "What people use", usage, by_terms("event", "Action", 10, "y0"), [count("Times used")], "bar_horizontal", colors=(MODEL,), legend=False, labels=True), 16, {}),
              (b.xy("u-area", "Most opened areas", usage, by_terms("area_name", "Area", 10, "y0"), [count("Times opened")], "bar_horizontal", colors=(MODEL,), query="event: area_opened", legend=False, labels=True), 16, {}),
              (b.xy("u-days", "How far ahead people look", usage, by_filters("Chosen day", [("Past", "days_from_today < 0"), ("Today", "days_from_today: 0"), ("1-7 days", "days_from_today >= 1 and days_from_today <= 7"),
                    ("8-30 days", "days_from_today >= 8")]), [count("Times chosen")], "bar", colors=(MODEL,), query="event: date_chosen", legend=False, labels=True), 16, {})]),
        (15, [(b.table("u-slow", "Speed per route (milliseconds)", app, {"r": by_terms("route", "Route", 12, "p"), "n": count("Requests"), "m": metric("median", "duration_ms", "Median", 0),
                    "p": metric("percentile", "duration_ms", "95th percentile", 0, percentile=95)}, req), 24, {}),
              (b.table("u-bad", "Refused and failed requests", app, {"r": by_terms("route", "Route", 10, "n"), "s": by_terms("status", "Status", 5, "n", kind="number"), "n": count("Requests")}, req + " and status >= 400"), 24, {})]),
    ]
    b.dashboard("cc-usage", "Usage of the app", "Live: refreshes every 10 seconds", rows, "now-3h", "now", 10000, [("org", "Organization", usage), ("synthetic", "Synthetic (test traffic)", usage)])

    rule = lambda r, f, label, **k: metric("average", f, label, where=f'rule: "{r}"', **k)
    names = (("Model", "Model"), ("Same day last week", "Same day last week"), ("28-day average", "28-day average"))
    ahead = [("1 day", 'horizon: "1 day"'), ("2-7 days", 'horizon: "2-7 days"'), ("8-14 days", 'horizon: "8-14 days"'), ("15-30 days", 'horizon: "15-30 days"'), ("31-45 days", 'horizon: "31-45 days"')]
    rows = [
        (7, [(b.tile("h-mae", "Model error, last 28 days", metrics, last("mae_28d", "MAE", 3, where="rule: Model and mae_28d: *"), subtitle="Alert above 2.65"), 12, {}),
             (b.tile("h-avg", "28-day average rule, same days", metrics, last("mae_28d", "MAE", 3, where='rule: "28-day average" and mae_28d: *'), subtitle="Alert if this is lower than the model"), 12, {}),
             (b.tile("h-hit", "Top-10 hotspots found", metrics, metric("average", "top10_hit_rate", "Hit rate", 1, True, "rule: Model"), subtitle="Average of the period"), 12, {}),
             (b.tile("h-age", "Age of the newest complete crime data", metrics, last("data_age_days", "Days", 0), subtitle="Days; 7 to 10 is normal"), 12, {})]),
        (15, [(b.xy("h-28", "Error of the last 28 days, one day ahead", metrics, by_time("date"), [rule(r, "mae_28d", l) for r, l in names], colors=(MODEL, WEEK, THIRD), y_title="MAE (crimes per area per day)",
                    limit=(2.65, "Alert limit 2.65")), 48, {})]),
        # error = predicted - actual: above 0 the model expected too many crimes
        (15, [(b.xy("h-bias", "Too high (above 0) or too low (below 0), week by week", pred, by_time("date", "1w"), [metric("average", "error", "Predicted minus actual")], colors=(MODEL,), y_title="Crimes per area per day",
                    query="kind: next_day", legend=False, limit=(0, "0")), 24, {}),
              (b.xy("h-saved", "Saved forecasts against the real numbers, last 30 days", pred, by_time("date"), [metric("average", "actual", "Actual", 1), metric("average", "predicted", "Saved forecast", 1)], "bar",
                    colors=(ACTUAL, MODEL), y_title="Crimes per area", query="kind: saved and actual: *"), 24, {"timeRange": {"from": "now-30d", "to": "now"}})]),
        (15, [(b.xy("h-high", "Areas where the model expects too many crimes", pred, by_terms("area_name", "Area", 10, "y0"), [metric("average", "error", "Predicted minus actual, per day")], "bar_horizontal",
                    colors=(MODEL,), query="kind: next_day", legend=False, labels=True), 24, {}),
              (b.xy("h-low", "Areas where the model expects too few crimes", pred, by_terms("area_name", "Area", 10, "y0", "asc"), [metric("average", "error", "Predicted minus actual, per day")], "bar_horizontal",
                    colors=(WEEK,), query="kind: next_day", legend=False, labels=True), 24, {})]),
        (14, [(b.table("h-worst", "Biggest mistakes to investigate (20 crimes or more away from the real number)", pred, {"d": by_time("date", "1d", "Day"), "a": by_terms("area_name", "Area", 5, "e"),
                    "p": metric("average", "predicted", "Predicted", 1), "r": metric("average", "actual", "Actual", 0), "e": metric("max", "abs_error", "Difference", 1)}, "kind: next_day and abs_error >= 20", largest="e"), 48, {})]),
        (15, [(b.xy("h-ahead", "Error by days ahead (2026, replayed every Monday)", pred, by_filters("Days after the latest data", ahead),
                    [metric("average", "abs_error", "Model"), metric("average", "abs_error_lastweek", "Same day last week"), metric("average", "abs_error_mean28", "28-day average")], "bar", colors=(MODEL, WEEK, THIRD),
                    y_title="MAE", query="kind: simulated and actual: *", labels=True), 24, {}),
              (b.xy("h-hitahead", "Top-10 hotspots found, by days ahead", pred, by_filters("Days after the latest data", ahead), [metric("average", "hotspot_hit", "Top-10 found", 0, True)], "bar", colors=(MODEL,),
                    query="kind: simulated and actual: *", legend=False, labels=True), 24, {})]),
        (14, [(b.table("h-area", "Error per area", pred, {"a": by_terms("area_name", "Area", 77, "e"), "y": metric("average", "actual", "Actual per day", 1), "p": metric("average", "predicted", "Predicted per day", 1),
                    "e": metric("average", "abs_error", "Model error", 2), "m": metric("average", "abs_error_mean28", "28-day average error", 2)}, "kind: next_day"), 24, {}),
              (b.table("h-log", "Checks, retraining and model changes", app, {"t": by_time("@timestamp", "m", "Time"), "k": by_terms("kind", "What", 5), "a": {**by_terms("action", "Step", 8), "params": {**by_terms("action", "Step", 8)["params"], "missingBucket": True, "otherBucket": True}},
                    "n": count("Records")}, "kind: (accuracy_check or retraining or model or refresh or forecast_saved)"), 24, {"timeRange": {"from": "now-30d", "to": "now"}})]),
    ]
    b.dashboard("cc-model-health", "Model health", "Accuracy of the live model against two simple rules", rows, "2026-01-01T00:00:00.000Z", "now", 60000)
    return b


def main():
    kb = httpx.Client(base_url=KIBANA, auth=("elastic", env()["ELASTIC_PASSWORD"]), headers={"kbn-xsrf": "setup"}, timeout=120)
    for _ in range(100):
        try:
            if kb.get("/api/status").json()["status"]["overall"]["level"] == "available":
                break
        except Exception:
            pass
        time.sleep(3)

    def call(method, path, ok=(200, 204), **kw):
        r = kb.request(method, path, **kw)
        if r.status_code not in ok:
            sys.exit(f"{method} {path}: {r.status_code} {r.text[:800]}")
        return r.json() if r.content else {}

    if kb.get("/api/spaces/space/customer").status_code == 404:
        call("POST", "/api/spaces/space", json={"id": "customer", "name": "Crime forecast", "description": "Read-only space, to demonstrate access rights", "initials": "CF", "color": "#e76624"})
    call("PUT", "/api/security/role/cc_customer", json={
        "elasticsearch": {"cluster": [], "indices": [{"names": ["cc-crimes", "cc-predictions", "cc-error-per-year", "cc-areas"], "privileges": ["read", "view_index_metadata"]}]},
        "kibana": [{"spaces": ["customer"], "base": [], "feature": {"dashboard_v2": ["minimal_read"], "maps_v2": ["read"]}}]})
    os.makedirs(os.path.join(HERE, "kibana"), exist_ok=True)
    for prefix, builder, home in (("/s/customer", customer(), "cc-customer"), ("", team(), "cc-usage")):
        # Crime times are Chicago local times stored without a zone, so Kibana must not shift them
        call("POST", f"{prefix}/internal/kibana/settings", json={"changes": {"dateFormat:tz": "UTC", "defaultRoute": f"/app/dashboards#/view/{home}", "theme:darkMode": "enabled"}}, headers={"x-elastic-internal-origin": "Kibana"})
        body = builder.ndjson()
        with open(os.path.join(HERE, "kibana", f"{builder.space}.ndjson"), "w") as f:
            f.write(body)
        r = call("POST", f"{prefix}/api/saved_objects/_import?overwrite=true", files={"file": ("d.ndjson", body)})
        print(builder.space, "imported" if r["success"] else json.dumps(r)[:2000], r.get("successCount"))


if __name__ == "__main__":
    main()
