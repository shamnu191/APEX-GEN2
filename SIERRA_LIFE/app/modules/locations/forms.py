from flask_wtf import FlaskForm
from flask_wtf.file import FileAllowed, FileField, FileRequired
from wtforms import SelectField, StringField, SubmitField
from wtforms.validators import DataRequired, Length, Optional


class LocationForm(FlaskForm):
    warehouse_id = SelectField("Warehouse", coerce=int, validators=[DataRequired()])
    rack = StringField("Rack", validators=[Optional(), Length(max=120)])
    level = StringField("Level", validators=[Optional(), Length(max=80)])
    submit = SubmitField("Save Location")


class LocationUploadForm(FlaskForm):
    file = FileField("Excel file", validators=[FileRequired(), FileAllowed(["xlsx"], "Upload an .xlsx file.")])
    submit = SubmitField("Validate Excel")
