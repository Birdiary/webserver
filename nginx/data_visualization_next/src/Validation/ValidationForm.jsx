import { useState, useEffect } from "react";
import options from '../helpers/labels';
import { Grid, Tab, Box, Button, Autocomplete, TextField } from "@mui/material";
import language from "../languages/languages";


function ValidationForm(props) {
    function handleInputChange(event, value) {
        //console.log(value);
        props.setBird(value)
      }

  // labels.js holds both "Human" and "Mensch": show only the one matching the
  // UI language, pinned to the top since it is a frequent validation choice.
  const humanOptionLabel = props.language === "de" ? "Mensch" : "Human";
  const validationOptionKeys = Object.keys(options.validationOptions)
    .filter((optionLabel) => optionLabel !== "Mensch" && optionLabel !== "Human");
  validationOptionKeys.unshift(humanOptionLabel);

  return <div>

    <Autocomplete
    freeSolo
    id="combo-box-demo"
    options={validationOptionKeys}
    sx={{ width: 300 }}
    onInputChange= {handleInputChange}
    value={props.bird}
    renderInput={(params) => <TextField {...params} label={language[props.language]["validation"]["form"]}/>}
  />


  </div>


}


export default ValidationForm