import os
import json
import re
from io import StringIO
from flask import Flask, request, render_template, send_file, session
import pandas as pd

try:
    from openai import OpenAI
except Exception:
    OpenAI = None

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "change-this-secret-key")

POSSIBLE_AREA_COLUMNS = [
    "WORK DIVISION", "Work Division",
    "DIVISION DESCRIPTION", "Division Description",
    "DIVISION", "Division",
    "DEPARTMENT", "Department",
    "AREA", "Area",
    "Custom Block", "CUSTOM BLOCK",
    "Division Desc", "DIVISION DESC",
]

PRE_TIED_AREA_COLUMNS = ["DEPARTMENT", "Department"]
PRE_TIED_LOCATION_COLUMNS = ["SALES FLOOR LOCATION", "Sales Floor Location"]

COLUMN_ALIASES = {
    "cartons": ["FULL CASE CARTONS", "Full Case Cartons", "full case cartons", "Cartons", "CARTONS"],
    "eaches": ["FULL CASE EACHES", "Full Case Eaches", "full case eaches", "Eaches", "EACHES"],
    "repack": ["REPACK EACHES", "Repack Eaches", "repack eaches", "REPACK SSPS", "Repack SSPS"],
}

IMPACT_STYLES = {
    "LOW IMPACT": {"bg": "#dcfce7", "color": "#15803d", "border": "#15803d"},
    "MEDIUM IMPACT": {"bg": "#fef3c7", "color": "#d97706", "border": "#d97706"},
    "HIGH IMPACT": {"bg": "#fee2e2", "color": "#dc2626", "border": "#dc2626"},
}


def find_column(df, possible_names):
    cleaned_columns = {str(col).strip().lower().replace("_", " "): col for col in df.columns}

    for name in possible_names:
        key = name.strip().lower().replace("_", " ")
        if key in cleaned_columns:
            return cleaned_columns[key]

    keywords = ["division", "department", "area", "custom block"]
    for col in df.columns:
        col_clean = str(col).strip().lower().replace("_", " ")
        if any(keyword in col_clean for keyword in keywords):
            return col

    return None


def to_number(series):
    return pd.to_numeric(series, errors="coerce").fillna(0)


def get_impact(cartons):
    if cartons <= 50:
        return "LOW IMPACT"
    if cartons <= 100:
        return "MEDIUM IMPACT"
    return "HIGH IMPACT"


def clean_department_name(value):
    text = str(value).strip()
    text = re.sub(r"^\d+\s*-\s*", "", text)
    return text.title()


def extract_trailer_number(df):
    for col in df.columns:
        for value in df[col].dropna().astype(str):
            match = re.search(r"Trailer\s*#\s*([A-Za-z0-9]+)", value, re.IGNORECASE)
            if match:
                return f"Trailer {match.group(1)}"

    for col in df.columns:
        for value in df[col].dropna().astype(str):
            match = re.search(r"\b\d{7}[A-Za-z]{4}\b", value)
            if match:
                return f"Trailer {match.group(0)}"

    return None


def remove_metadata_and_total_rows(df, area_col):
    df["_area"] = df[area_col].astype(str).str.strip()
    df = df[df["_area"].notna()]
    df = df[df["_area"].str.lower() != "nan"]

    excluded_starts = (
        "are all rows displayed:",
        "number of rows:",
        "time period:",
        "data time window:",
        "begin:",
        "end:",
        "filters:",
        "name:",
        "type:",
        "pattern:",
        "exported at:",
        "card id:",
        "card name:",
    )

    area_lower = df["_area"].str.lower().str.strip()
    df = df[~area_lower.eq("total")]
    df = df[~area_lower.str.startswith(excluded_starts)]
    return df


def read_csv_file(file_storage):
    raw = file_storage.read()
    text = raw.decode("utf-8-sig", errors="ignore")
    df = pd.read_csv(StringIO(text))
    df.columns = [str(col).strip() for col in df.columns]
    return df


def parse_not_pre_tied_csv(file_storage):
    df = read_csv_file(file_storage)
    csv_trailer_number = extract_trailer_number(df)

    area_col = find_column(df, POSSIBLE_AREA_COLUMNS)
    cartons_col = find_column(df, COLUMN_ALIASES["cartons"])
    eaches_col = find_column(df, COLUMN_ALIASES["eaches"])
    repack_col = find_column(df, COLUMN_ALIASES["repack"])

    if area_col is None:
        raise ValueError("Could not find a Division/Area column in the Not Pre-Tied CSV.")
    if cartons_col is None:
        raise ValueError("Could not find FULL CASE CARTONS in the Not Pre-Tied CSV.")

    df = remove_metadata_and_total_rows(df, area_col)

    df["_area"] = df[area_col].astype(str).str.strip()
    df["_cartons"] = to_number(df[cartons_col])
    df["_eaches"] = to_number(df[eaches_col]) if eaches_col else 0
    df["_repack"] = to_number(df[repack_col]) if repack_col else 0

    df = df[(df["_cartons"] > 0) | (df["_eaches"] > 0) | (df["_repack"] > 0)]

    grouped = (
        df.groupby("_area", as_index=False)
        .agg(cartons=("_cartons", "sum"), eaches=("_eaches", "sum"), repack=("_repack", "sum"))
        .sort_values("cartons", ascending=False)
    )

    rows = []
    for _, row in grouped.iterrows():
        rows.append({
            "area": str(row["_area"]),
            "base_area": str(row["_area"]),
            "cartons": int(round(row["cartons"])),
            "eaches": int(round(row["eaches"])),
            "repack": int(round(row["repack"])),
        })

    return rows, csv_trailer_number


def parse_pre_tied_csv(file_storage):
    df = read_csv_file(file_storage)
    csv_trailer_number = extract_trailer_number(df)

    area_col = find_column(df, PRE_TIED_AREA_COLUMNS)
    location_col = find_column(df, PRE_TIED_LOCATION_COLUMNS)
    cartons_col = find_column(df, COLUMN_ALIASES["cartons"])
    eaches_col = find_column(df, COLUMN_ALIASES["eaches"])
    repack_col = find_column(df, COLUMN_ALIASES["repack"])

    if area_col is None:
        raise ValueError("Could not find DEPARTMENT column in the Pre-Tied CSV.")
    if cartons_col is None:
        raise ValueError("Could not find FULL CASE CARTONS in the Pre-Tied CSV.")

    if location_col:
        df["_location"] = df[location_col].astype(str).str.strip()
        location_lower = df["_location"].str.lower().str.strip()
        excluded_starts = (
            "total",
            "exported at:",
            "card id:",
            "card name:",
            "are all rows displayed:",
            "number of rows:",
            "time period:",
            "data time window:",
            "begin:",
            "end:",
            "filters:",
            "name:",
            "type:",
            "pattern:",
        )
        df = df[~location_lower.str.startswith(excluded_starts)]
    else:
        df["_location"] = ""

    df["_area"] = df[area_col].astype(str).str.strip()
    df = df[df["_area"].notna()]
    df = df[df["_area"].str.lower() != "nan"]
    df = df[df["_area"].str.strip() != ""]

    df["_area"] = df["_area"].apply(clean_department_name)
    df["_cartons"] = to_number(df[cartons_col])
    df["_eaches"] = to_number(df[eaches_col]) if eaches_col else 0
    df["_repack"] = to_number(df[repack_col]) if repack_col else 0

    df = df[(df["_cartons"] > 0) | (df["_eaches"] > 0) | (df["_repack"] > 0)]

    grouped = (
        df.groupby("_area", as_index=False)
        .agg(
            cartons=("_cartons", "sum"),
            eaches=("_eaches", "sum"),
            repack=("_repack", "sum"),
            locations=("_location", lambda x: ", ".join(sorted(set([v for v in x if v and v.lower() != "nan"]))))
        )
        .sort_values("cartons", ascending=False)
    )

    rows = []
    for _, row in grouped.iterrows():
        area_name = str(row["_area"])
        locations = str(row.get("locations", "")).strip()
        display_area = f"{area_name} ({locations})" if locations else area_name

        rows.append({
            "area": display_area,
            "base_area": area_name,
            "cartons": int(round(row["cartons"])),
            "eaches": int(round(row["eaches"])),
            "repack": int(round(row["repack"])),
        })

    return rows, csv_trailer_number


def section_summary(label, rows):
    return {
        "label": label,
        "rows": rows[:6],
        "all_rows": rows,
        "cartons": sum(r["cartons"] for r in rows),
        "eaches": sum(r["eaches"] for r in rows),
        "repack": sum(r["repack"] for r in rows),
    }


def summarize_trailer(date_label, day_label, trailer_type, trailer_number, not_pre_tied_rows, pre_tied_rows):
    sections = []

    if not_pre_tied_rows:
        sections.append(section_summary("Not Pre-Tied", not_pre_tied_rows))

    if pre_tied_rows:
        sections.append(section_summary("Pre-Tied", pre_tied_rows))

    total_cartons = sum(s["cartons"] for s in sections)
    total_eaches = sum(s["eaches"] for s in sections)
    total_repack = sum(s["repack"] for s in sections)

    not_pre_tied_cartons = sum(
        s["cartons"] for s in sections if s["label"] == "Not Pre-Tied"
    )

    pre_tied_cartons = sum(
        s["cartons"] for s in sections if s["label"] == "Pre-Tied"
    )

    pre_tied_percent = round(
        (pre_tied_cartons / total_cartons * 100), 1
    ) if total_cartons > 0 else 0

    impact = get_impact(total_cartons)

    if not_pre_tied_rows:
        top_area = not_pre_tied_rows[0]["base_area"]
    elif pre_tied_rows:
        top_area = pre_tied_rows[0]["base_area"]
    else:
        top_area = "Transition Freight"

    return {
        "date": date_label,
        "day": day_label,
        "type": trailer_type,
        "trailer": trailer_number or "Trailer not entered",
        "headline": f"{top_area} Coming In",
        "impact": impact,
        "impact_style": IMPACT_STYLES[impact],
        "cartons": total_cartons,
        "eaches": total_eaches,
        "repack": total_repack,
        "not_pre_tied_cartons": not_pre_tied_cartons,
        "pre_tied_cartons": pre_tied_cartons,
        "pre_tied_percent": pre_tied_percent,
        "sections": sections,
    }


def combine_overall(trailers):
    totals = {}

    for trailer in trailers:
        for section in trailer["sections"]:
            category = section["label"]
            for row in section["all_rows"]:
                area = row.get("base_area", row["area"])
                key = f"{category}: {area}"

                if key not in totals:
                    totals[key] = {
                        "area": area,
                        "category": category,
                        "cartons": 0,
                        "eaches": 0,
                        "repack": 0,
                    }

                totals[key]["cartons"] += row["cartons"]
                totals[key]["eaches"] += row["eaches"]
                totals[key]["repack"] += row["repack"]

    return sorted(totals.values(), key=lambda item: item["cartons"], reverse=True)



def combine_overall_by_category(trailers, category_name):
    totals = {}

    for trailer in trailers:
        for section in trailer["sections"]:
            if section["label"] != category_name:
                continue

            for row in section["all_rows"]:
                area = row.get("base_area", row["area"])

                if area not in totals:
                    totals[area] = {
                        "area": area,
                        "cartons": 0,
                        "eaches": 0,
                        "repack": 0,
                    }

                totals[area]["cartons"] += row["cartons"]
                totals[area]["eaches"] += row["eaches"]
                totals[area]["repack"] += row["repack"]

    return sorted(totals.values(), key=lambda item: item["cartons"], reverse=True)


def build_day_freight_rows(trailers):
    rows = []

    for trailer in trailers:
        label = f"{trailer['date']} {trailer['day']}".strip()

        not_pre_tied_cartons = sum(
            section["cartons"]
            for section in trailer["sections"]
            if section["label"] == "Not Pre-Tied"
        )

        pre_tied_cartons = sum(
            section["cartons"]
            for section in trailer["sections"]
            if section["label"] == "Pre-Tied"
        )

        rows.append({
            "day_label": label,
            "trailer": trailer["trailer"],
            "type": trailer["type"],
            "not_pre_tied_cartons": not_pre_tied_cartons,
            "pre_tied_cartons": pre_tied_cartons,
            "total_cartons": not_pre_tied_cartons + pre_tied_cartons,
            "impact": trailer["impact"],
            "impact_style": trailer["impact_style"],
        })

    return sorted(rows, key=lambda item: item["total_cartons"], reverse=True)

def generate_ai_wording(trailers, overall_rows):
    default_intro = "Below is the upcoming transition freight forecast based on future POG reporting."

    not_pre_tied_total = sum(
        section["cartons"]
        for trailer in trailers
        for section in trailer["sections"]
        if section["label"] == "Not Pre-Tied"
    )

    pre_tied_total = sum(
        section["cartons"]
        for trailer in trailers
        for section in trailer["sections"]
        if section["label"] == "Pre-Tied"
    )

    category_parts = []
    if not_pre_tied_total:
        category_parts.append(f"Not Pre-Tied: {not_pre_tied_total} cartons")
    if pre_tied_total:
        category_parts.append(f"Pre-Tied: {pre_tied_total} cartons")

    if category_parts:
        default_intro += " This includes " + ", ".join(category_parts) + "."

    if overall_rows:
        default_intro += f" The biggest visibility is in <strong>{overall_rows[0]['area']}</strong>"
        if len(overall_rows) >= 3:
            default_intro += f", followed by <strong>{overall_rows[1]['area']}</strong> and <strong>{overall_rows[2]['area']}</strong>."
        else:
            default_intro += "."

    default_footer = "Please use this visibility to plan transition space, breakout priorities, and upcoming workload. Thank you."

    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key or OpenAI is None:
        return default_intro, default_footer

    try:
        client = OpenAI(api_key=api_key)
        payload = {
            "trailers": trailers,
            "overall_top_areas": overall_rows[:8],
            "rules": {
                "do_not_change_numbers": True,
                "tone": "concise retail inbound leadership email",
                "mention_pre_tied_and_not_pre_tied_if_present": True,
            },
        }

        response = client.responses.create(
            model=os.environ.get("OPENAI_MODEL", "gpt-4.1-mini"),
            input=[
                {"role": "system", "content": "You write concise operational wording for a retail inbound transition freight forecast email. Return only valid JSON."},
                {"role": "user", "content": json.dumps(payload)},
            ],
            text={
                "format": {
                    "type": "json_schema",
                    "name": "transition_email_wording",
                    "schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "intro_html": {"type": "string"},
                            "footer_note": {"type": "string"},
                        },
                        "required": ["intro_html", "footer_note"],
                    },
                }
            },
        )

        data = json.loads(response.output_text)
        return data.get("intro_html", default_intro), data.get("footer_note", default_footer)

    except Exception:
        return default_intro, default_footer


@app.route("/", methods=["GET"])
def index():
    return render_template("index.html")


@app.route("/generate", methods=["POST"])
def generate():
    dates = request.form.getlist("dates")
    days = request.form.getlist("days")
    types = request.form.getlist("types")
    trailer_numbers = request.form.getlist("trailers")

    not_pre_tied_files = request.files.getlist("not_pre_tied_files")
    pre_tied_files = request.files.getlist("pre_tied_files")

    trailer_summaries = []

    max_rows = max(len(not_pre_tied_files), len(pre_tied_files), len(dates))

    for i in range(max_rows):
        not_pre_tied_rows = []
        pre_tied_rows = []
        detected_trailer_numbers = []

        if i < len(not_pre_tied_files):
            file = not_pre_tied_files[i]
            if file and file.filename:
                not_pre_tied_rows, csv_trailer_number = parse_not_pre_tied_csv(file)
                if csv_trailer_number:
                    detected_trailer_numbers.append(csv_trailer_number)

        if i < len(pre_tied_files):
            file = pre_tied_files[i]
            if file and file.filename:
                pre_tied_rows, csv_trailer_number = parse_pre_tied_csv(file)
                if csv_trailer_number:
                    detected_trailer_numbers.append(csv_trailer_number)

        if not not_pre_tied_rows and not pre_tied_rows:
            continue

        date_label = dates[i] if i < len(dates) and dates[i] else f"File {i + 1}"
        day_label = days[i] if i < len(days) and days[i] else ""
        trailer_type = types[i] if i < len(types) and types[i] else "RDC"

        manual_trailer = trailer_numbers[i] if i < len(trailer_numbers) and trailer_numbers[i] else ""
        auto_trailer = detected_trailer_numbers[0] if detected_trailer_numbers else "Trailer not entered"
        trailer_number = manual_trailer or auto_trailer

        trailer_summaries.append(
            summarize_trailer(
                date_label,
                day_label,
                trailer_type,
                trailer_number,
                not_pre_tied_rows,
                pre_tied_rows,
            )
        )

    if not trailer_summaries:
        return "No files uploaded.", 400

    overall_rows = combine_overall(trailer_summaries)
    total_cartons = sum(trailer["cartons"] for trailer in trailer_summaries)
    total_eaches = sum(trailer["eaches"] for trailer in trailer_summaries)
    total_repack = sum(trailer["repack"] for trailer in trailer_summaries)

    not_pre_tied_total = sum(
        section["cartons"]
        for trailer in trailer_summaries
        for section in trailer["sections"]
        if section["label"] == "Not Pre-Tied"
    )

    pre_tied_total = sum(
        section["cartons"]
        for trailer in trailer_summaries
        for section in trailer["sections"]
        if section["label"] == "Pre-Tied"
    )

    intro_html, footer_note = generate_ai_wording(trailer_summaries, overall_rows)

    subtitle_parts = [f"{trailer['date']} {trailer['day']}".strip() for trailer in trailer_summaries]
    first_type = trailer_summaries[0]["type"] if trailer_summaries else "RDC"
    subtitle = " and ".join(subtitle_parts) + f" • {first_type}"

    html = render_template(
        "email_template.html",
        subtitle=subtitle,
        intro_html=intro_html,
        footer_note=footer_note,
        trailers=trailer_summaries,
        overall_rows=overall_rows[:8],
        not_pre_tied_rows=combine_overall_by_category(trailer_summaries, "Not Pre-Tied")[:8],
        pre_tied_rows=combine_overall_by_category(trailer_summaries, "Pre-Tied")[:8],
        day_rows=build_day_freight_rows(trailer_summaries),
        total_cartons=total_cartons,
        total_eaches=total_eaches,
        total_repack=total_repack,
        not_pre_tied_total=not_pre_tied_total,
        pre_tied_total=pre_tied_total,
        max_cartons=max([row["cartons"] for row in overall_rows] or [1]),
        max_not_pre_tied_cartons=max([row["cartons"] for row in combine_overall_by_category(trailer_summaries, "Not Pre-Tied")] or [1]),
        max_pre_tied_cartons=max([row["cartons"] for row in combine_overall_by_category(trailer_summaries, "Pre-Tied")] or [1]),
        max_day_cartons=max([row["total_cartons"] for row in build_day_freight_rows(trailer_summaries)] or [1]),
    )

    session["last_html"] = html
    return render_template("result.html", html=html)


@app.route("/download")
def download():
    html = session.get("last_html")
    if not html:
        return "No generated email found.", 404

    output_path = "/tmp/transition_forecast_email.html"
    with open(output_path, "w", encoding="utf-8") as file:
        file.write(html)

    return send_file(output_path, as_attachment=True, download_name="transition_forecast_email.html")


if __name__ == "__main__":
    app.run(debug=True)
