from flask_wtf import FlaskForm
from flask_wtf.file import FileAllowed, FileField, FileRequired
from wtforms import HiddenField, SelectField, StringField, SubmitField
from wtforms.validators import DataRequired, Length, Regexp, Optional


class ItemForm(FlaskForm):
    item_code = StringField("Item Code", validators=[DataRequired(), Length(max=100)])
    nupco_code = StringField(
        "NUPCO Trade Code",
        validators=[Optional(), Length(max=64), Regexp(r"^[0-9]+$", message="NUPCO Trade Code must contain digits only.")],
    )
    item_name = StringField("Item Name", validators=[DataRequired(), Length(max=300)])
    item_type_id = SelectField("Item Type", coerce=int, choices=[], validators=[Optional()])
    supplier_id = HiddenField("Supplier", validators=[DataRequired()])
    product_image = FileField("Product Image", validators=[FileAllowed(["jpg", "jpeg", "png", "webp"], "Product Image must be JPG, JPEG, PNG or WEBP.")])
    submit = SubmitField("Save Item")


class ItemUploadForm(FlaskForm):
    file = FileField("Excel file", validators=[FileRequired(), FileAllowed(["xlsx"], "Only .xlsx files are supported.")])
    submit = SubmitField("Validate & Preview")
