import React from 'react';
import Button from '@mui/material/Button';
import TextField from '@mui/material/TextField';
import Autocomplete from '@mui/material/Autocomplete';
import InputLabel from '@mui/material/InputLabel';
import MenuItem from '@mui/material/MenuItem';
import Select from '@mui/material/Select';
import FormHelperText from '@mui/material/FormHelperText';
import requests from '../helpers/requests'
import { useCallback, useMemo, useRef, useState } from 'react'
import { MapContainer, Marker, Popup, TileLayer, useMapEvents, } from 'react-leaflet'
import Box from '@mui/material/Box';
import CircularProgress from '@mui/material/CircularProgress';
import { blue } from '@mui/material/colors';
import Fab from '@mui/material/Fab';
import CheckIcon from '@mui/icons-material/Check';
import HourglassTopIcon from '@mui/icons-material/HourglassTop';
import Dialog from '@mui/material/Dialog';
import DialogActions from '@mui/material/DialogActions';
import DialogContent from '@mui/material/DialogContent';
import DialogContentText from '@mui/material/DialogContentText';
import DialogTitle from '@mui/material/DialogTitle';
import Checkbox from '@mui/material/Checkbox';
import Radio from '@mui/material/Radio';
import RadioGroup from '@mui/material/RadioGroup';
import FormControlLabel from '@mui/material/FormControlLabel';
import FormControl from '@mui/material/FormControl';
import FormLabel from '@mui/material/FormLabel';
import Stepper from '@mui/material/Stepper';
import Step from '@mui/material/Step';
import StepLabel from '@mui/material/StepLabel';
import './CreateStation.css';
import { Link } from 'react-router-dom';
import language from '../languages/languages';
import L from "leaflet";
import { encryptAesCbcBase64 } from '../helpers/aes';
import { AuthContext } from '../context/AuthContext';

const center = {
  lat: 51.9606649,
  lng: 7.6261347,
}

const SOFTWARE_VALUES = ['birdiary', 'duisbird'];
const normalizeSoftware = (value) => {
  const normalized = (value || '').toLowerCase();
  return SOFTWARE_VALUES.includes(normalized) ? normalized : SOFTWARE_VALUES[0];
};

const EMAIL_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const isValidEmail = (value = '') => {
  if (typeof value !== 'string') {
    return false;
  }
  const trimmed = value.trim();
  if (!trimmed) {
    return false;
  }
  return EMAIL_REGEX.test(trimmed);
};








function DraggableMarker({ position, handler }) {
  const markerRef = useRef(null)
  const eventHandlers = useMemo(
    () => ({
      dragend() {
        const marker = markerRef.current
        if (marker != null) {
          handler(marker.getLatLng())
        }
      },
    }),
    [],
  )


  return (
    <Marker
      draggable={true}
      eventHandlers={eventHandlers}
      position={position}
      ref={markerRef}>
      <Popup minWidth={90}>
        <span >
          {JSON.stringify(position)}
        </span>
      </Popup>
    </Marker>
  )
}

class CreateStation extends React.Component {
  constructor(props) {
    super(props);
    this.state = {
      position: center,
      mail: "",
      open: false,
      finished: false,
      checked: false,
      senseboxChecked: false,
      senseboxCreated: false,
      SSID: "",
      pwd: "",
      type: "observer",
      name: "",
      description: "",
      downloadReady: false,
      DialogText: language[props.language]["createStation"]["creating"],
      rotation: 90,
      time: 5,
      id: "",
      numberVisualExamples: 6,
      detectionThreshold: 0.3,
      deleteMinutes: 20,
      creatingImage : false,
      stationSoftware: SOFTWARE_VALUES[0],
      submitAttempted: false,
      mailTouched: false,
      activeStep: 0
    };
    this.handler = this.handler.bind(this)
    this.secretKey = import.meta.env.VITE_SECRET_KEY;
    this.secretIV = import.meta.env.VITE_SECRET_IV;
  }



  handler(value) {
    this.setState({
      position: value,
    })
  }

  handleNext = () => {
    this.setState((s) => ({ activeStep: Math.min(s.activeStep + 1, 2) }));
  };

  handleBack = () => {
    this.setState((s) => ({ activeStep: Math.max(s.activeStep - 1, 0) }));
  };

  handleChange = (event) => {
    var value = event.target.value
    this.setState({ name: value });
  };

  handleDescriptionChange = (event) => {
    var value = event.target.value
    this.setState({ description: value });
  };

  handlePositionChange = (event) => {
    var value = JSON.parse(event.target.value)
    this.setState({ position: value });
  };

  handleMailChange = (event, value) => {
    var value = event.target.value
    this.setState((prevState) => ({
      mail: value,
      mailTouched: prevState.mailTouched || Boolean(value)
    }));
    if (this.state.submitAttempted) {
      this.setState({ submitAttempted: false });
    }
  };

  handleMailBlur = () => {
    if (!this.state.mailTouched) {
      this.setState({ mailTouched: true });
    }
  };

  handleSSIDChange = (event, value) => {
    var value = event.target.value
    this.setState({ SSID: value });
  };

  handleRotationChange = (event, value) => {
    var value = event.target.value
    this.setState({ rotation: value });
  };

  handleTimeChange = (event, value) => {
    var value = event.target.value
    this.setState({ time: value });
  };

  handleTypeChange = (event, value) => {
    var value = event.target.value
    this.setState({ type: value });
  };

  handleStationSoftwareChange = (event) => {
    const value = normalizeSoftware(event.target.value)
    this.setState({ stationSoftware: value });
  };

  handlePwdChange = (event, value) => {
    var value = event.target.value
    this.setState({ pwd: value });
  };

  handledeleteMinutesChange = (event, value) => {
    var value = event.target.value
    this.setState({ deleteMinutes: value });
  };

  handledetectionThresholdChange = (event, value) => {
    var value = event.target.value
    this.setState({ detectionThreshold: value });
  };

  handlenumberVisualExamplesChange = (event, value) => {
    var value = event.target.value
    this.setState({ numberVisualExamples: value });
  };

  handleChecked = (event) => {
    ////console.log(event.target.checked)
    this.setState({ checked: event.target.checked });
  };

  handleSenseboxChecked = (event) => {
    ////console.log(event.target.checked)
    this.setState({ senseboxChecked: event.target.checked });
  };

  checkDownload = () => {
    const id = this.state.id;
    const self =this;
    self.setState({ finished: false, downloadReady: false, DialogText: language[this.props.language]["createStation"]["creatingImage"] })
    requests.getImage(id)
    .then(function (res) {
      self.setState({ finished: true, downloadReady: true })
    })
    .catch(function (error) {
      if (error.response) {
        if (error.response.status=404)
        setTimeout(() => {
          self.checkDownload()
        }, 15000);
      }
    });
  }

  startImageAndCheckImage= () =>{
    if(!this.state.creatingImage){
      this.startImageCreation()
      this.setState({creatingImage: true})
    }
    this.checkDownload()
  }

  startImageCreation = async () => {
    const SSID = await encryptAesCbcBase64(this.state.SSID, this.secretKey, this.secretIV);
    const password = await encryptAesCbcBase64(this.state.pwd, this.secretKey, this.secretIV);
    const payload = {
    "wlanCredentials": {
      "SSID": SSID,
      "password": password
    },
    "rotation": this.state.rotation,
    "time": this.state.time
  }
  requests.createImage(this.state.id, payload)
}

  startDownload = () => {
    const id = this.state.id;
    window.open(requests.returnImageUrl(id), "_blank")
  }

  sendData = () => {
    const authContext = this.context || {};
    const ownerEmail = ((authContext.user && authContext.user.email) || '').trim();
    const normalizedEmail = (ownerEmail || this.state.mail || '').trim();
    const emailIsValid = normalizedEmail.length > 0 && isValidEmail(normalizedEmail);
    if (!this.state.checked || !emailIsValid) {
      this.setState({ submitAttempted: true });
      return;
    }

    const stationSoftware = normalizeSoftware(this.state.stationSoftware);
    const payload = {
      "name": this.state.name,
      "description": this.state.description,
      "location": this.state.position,
      "type": this.state.type,
      "software": stationSoftware,
      "mail": {
        "adresses": [normalizedEmail],
        "notifications": true
      },
      // "createSensebox": this.state.senseboxChecked,
    };

    if(this.state.type != "observer"){
      payload.advancedSettings ={deleteMinutes: parseInt(this.state.deleteMinutes), detectionThreshold: parseFloat(this.state.detectionThreshold)}
      if(this.state.type == "exhibit"){
        payload.advancedSettings.numberVisualExamples = parseInt(this.state.numberVisualExamples)
      }
    }

    const { token } = authContext;
    this.setState({ open: true, submitAttempted: false });
    requests.sendStation(payload, token)
      .then((res) => {
        var id = res.data.id
        if (res.data.sensebox_id != '') {
          var createdSensebox = true;
        }
        this.setState({ id: id, finished: true, senseboxCreated: false }) //TODO Change if sensevox Creation works
      })

  }

  render() {
    const self = this
    const langKey = this.props.language
    const createCopy = language[langKey]?.createStation || language.en.createStation
    const softwareLabels = createCopy.softwareOptions || (language.en?.createStation?.softwareOptions) || {}
    const authContext = this.context || {}
    const ownerEmail = ((authContext.user && authContext.user.email) || '').trim()
    const trimmedMail = (this.state.mail || '').trim()
    const effectiveEmail = ownerEmail || trimmedMail
    const emailMissing = effectiveEmail.length === 0
    const emailInvalid = effectiveEmail.length > 0 && !isValidEmail(effectiveEmail)
    const helperFallback = createCopy.mailHelper || ''
    const helperText = ownerEmail ? (createCopy.mailOwnerHelper || helperFallback) : helperFallback
    const hasManualError = (emailMissing || emailInvalid) && (this.state.mailTouched || this.state.submitAttempted)
    const manualErrorState = !ownerEmail && hasManualError
    const mailErrorKey = emailMissing ? "mailRequired" : "mailInvalid"
    const mailHelperText = manualErrorState
      ? (createCopy[mailErrorKey] || language.en.createStation[mailErrorKey])
      : helperText
    const canSubmit = this.state.checked && !emailMissing && !emailInvalid
    const wizard = createCopy.wizard || language.en.createStation.wizard
    const steps = [wizard["step1"], wizard["step2"], wizard["step3"]]
    const step1EmailOk = ownerEmail ? true : (!emailMissing && !emailInvalid)
    return (
      <div className="create-station-page">
        <div className="create-station-form">
        <Stepper activeStep={this.state.activeStep} alternativeLabel className="create-station-stepper">
          {steps.map((label) => (
            <Step key={label}><StepLabel>{label}</StepLabel></Step>
          ))}
        </Stepper>

        <div className="wizard-step" style={{ display: this.state.activeStep === 0 ? 'block' : 'none' }}>
        <div className="wizard-cols">
        <div className="wizard-col-main">
        <TextField style={{ width: "50vw" }}
          id="name"
          name="name"
          label={createCopy["name"]}
          value={this.state.name}
          onChange={this.handleChange}
        />
        <br />
        <br />
        <TextField style={{ width: "50vw" }}
          id="description"
          name="description"
          label={createCopy["descriptionLabel"]}
          helperText={createCopy["descriptionHelper"]}
          value={this.state.description}
          onChange={this.handleDescriptionChange}
          multiline
          minRows={3}
        />
        <br />
        <br />
        <TextField style={{ width: "50vw" }}
          id="mail"
          name="mail"
          label={createCopy["mail"]}
          value={ownerEmail || this.state.mail}
          required={!ownerEmail}
          disabled={Boolean(ownerEmail)}
          error={manualErrorState}
          helperText={mailHelperText}
          onChange={this.handleMailChange}
          onBlur={this.handleMailBlur}
        />
        <br />
        <br />
        <TextField style={{ width: "50vw" }}
          id="postion"
          name="position"
          label={createCopy["position"]}
          value={JSON.stringify(this.state.position)}
          onChange={this.handlePositionChange}
        />
        <FormControl className="wizard-type" style={{ width: "50vw" }}>
          <FormLabel id="demo-row-radio-buttons-group-label">{createCopy["type"]}</FormLabel>
          <span className="wizard-type-helper">{createCopy["typeHelper"]}</span>
          <RadioGroup
            row
            aria-labelledby="demo-row-radio-buttons-group-label"
            name="row-radio-buttons-group"
            value={this.state.type}
            onChange={this.handleTypeChange}
          >
            <FormControlLabel value="observer" control={<Radio />} label="Observer" />
            <FormControlLabel value="test" control={<Radio />} label="Test" />
            <FormControlLabel value="exhibit" control={<Radio />} label="Exhibit" />
          </RadioGroup>
        </FormControl>
        <FormControl style={{ width: "50vw", textAlign: "left" }}>
          <InputLabel>{createCopy["stationSoftwareLabel"]}</InputLabel>
          <Select
            value={this.state.stationSoftware}
            label={createCopy["stationSoftwareLabel"]}
            onChange={this.handleStationSoftwareChange}
          >
            {SOFTWARE_VALUES.map((value) => (
              <MenuItem key={value} value={value}>
                {softwareLabels[value] || value}
              </MenuItem>
            ))}
          </Select>
          <FormHelperText>{createCopy["stationSoftwareHelper"]}</FormHelperText>
        </FormControl>
        </div>
        <div className="wizard-col-side">
        <div className="wizard-map">
          <MapContainer center={center} zoom={13} style={{ height: "50vh", width: "50vw", display: "inline-block" }}
            whenReady={(map) => {
              map.target.on("click", function (e) {
                const { lat, lng } = e.latlng;
                const pos = { lat: lat, lng: lng }
                self.setState({ position: pos })
              });
            }}>
            <TileLayer
              attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
              url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
            />
            <DraggableMarker position={this.state.position} handler={this.handler} />
          </MapContainer>
        </div>
        </div>
        </div>
        </div>

        <div className="wizard-step" style={{ display: this.state.activeStep === 1 ? 'block' : 'none' }}>
        <p className="wizard-hint">{wizard["step2Hint"]}</p>
        <h4>{createCopy["stationConfig"]}</h4>
        <p className="wizard-config-intro">{createCopy["stationConfigText"]}</p>
        <div className="wizard-grid-2">
        <TextField style={{ width: "50vw" }}
          id="SSID"
          name="SSID"
          label={createCopy["ssid"]}
          value={this.state.SSID}
          onChange={this.handleSSIDChange}
        />
        <br />
        <br />
        <TextField style={{ width: "50vw" }}
          id="pwd"
          name="pwd"
          label={createCopy["pwd"]}
          type="password"
          autoComplete="current-password"
          value={this.state.pwd}
          onChange={this.handlePwdChange}
        />
        <br />
        <br/>
        <TextField style={{ width: "50vw" }}
          id="rotation"
          name="rotation"
          type= "number"
          label={createCopy["rotation"]}
          value={this.state.rotation}
          onChange={this.handleRotationChange}
        />
        <br />
        <br />
        <TextField style={{ width: "50vw" }}
          id="time"
          name="time"
          type= "number"
          label={createCopy["time"]}
          value={this.state.time}
          onChange={this.handleTimeChange}
        />
        <br />
        <br />
        {
          this.state.type != "observer" ?
          <>
          <TextField style={{ width: "50vw" }}
          type= "number"
          id="deleteMinutes"
          name="deleteMinutes"
          label={createCopy["deleteMinutes"]}
          value={this.state.deleteMinutes}
          onChange={this.handledeleteMinutesChange}
        />
        <br />
        <br />
        <TextField style={{ width: "50vw" }}
          id="detectionThreshold"
          name="detectionThreshold"
          label={createCopy["detectionThreshold"]}
          value={this.state.detectionThreshold}
          onChange={this.handledetectionThresholdChange}
          helperText={createCopy["detectionThresholdHelper"]}
          ></TextField>
          </>
          : ""
        }{
          this.state.type == "exhibit" ?
          <>
          <TextField style={{ width: "50vw" }}
          type= "number"
          id="numberVisualExamples"
          name="numberVisualExamples"
          label={createCopy["numberVisualExamples"]}
          value={this.state.numberVisualExamples}
          onChange={this.handlenumberVisualExamplesChange}
          ></TextField>
          </>: ""
        }
        </div>
        </div>

        <div className="wizard-step" style={{ display: this.state.activeStep === 2 ? 'block' : 'none' }}>
        <p className="wizard-hint">{wizard["step3Intro"]}</p>
        <dl className="wizard-summary">
          <div className="wizard-summary__row"><dt>{wizard["summaryName"]}</dt><dd>{this.state.name || wizard["summaryNotSet"]}</dd></div>
          <div className="wizard-summary__row"><dt>{wizard["summaryEmail"]}</dt><dd>{effectiveEmail || wizard["summaryNotSet"]}</dd></div>
          <div className="wizard-summary__row"><dt>{wizard["summaryLocation"]}</dt><dd>{Number(this.state.position.lat).toFixed(4)}, {Number(this.state.position.lng).toFixed(4)}</dd></div>
          <div className="wizard-summary__row"><dt>{wizard["summaryType"]}</dt><dd>{this.state.type}</dd></div>
          <div className="wizard-summary__row"><dt>{wizard["summarySoftware"]}</dt><dd>{softwareLabels[this.state.stationSoftware] || this.state.stationSoftware}</dd></div>
        </dl>
        <FormControlLabel className="wizard-privacy" control={<Checkbox checked={this.state.checked} onChange={this.handleChecked} />} label={createCopy["dataPrivacyText"]} />
        {this.state.checked ? "" : <p className="wizard-privacy-note">{createCopy["dataPrivacy"]}</p>}
        </div>

        <div className="wizard-nav">
          <Button onClick={this.handleBack} disabled={this.state.activeStep === 0}>{wizard["back"]}</Button>
          {this.state.activeStep < 2
            ? <Button variant="contained" onClick={this.handleNext} disabled={this.state.activeStep === 0 && !step1EmailOk}>{wizard["next"]}</Button>
            : <Button color="primary" variant="contained" type="submit" onClick={this.sendData} disabled={!canSubmit}>{createCopy["submit"]}</Button>}
        </div>
        </div>

        <br />
        <br />
        <Dialog
          open={this.state.open}
          aria-labelledby="alert-dialog-title"
          aria-describedby="alert-dialog-description"
        >
          <DialogTitle id="alert-dialog-title">
            {"Erstellen einer Station"}
          </DialogTitle>
          <DialogContent>
            <Box sx={{ m: 1, position: 'relative' }} >
              <Fab
                aria-label="save"
                color="primary"
              >
                {this.state.finished ? <CheckIcon /> : <HourglassTopIcon />}
              </Fab>
              {!this.state.finished && (
                <CircularProgress
                  size={68}
                  sx={{
                    color: blue[500],
                    position: 'absolute',
                    top: -6,
                    left: -6,
                    zIndex: 1,
                  }}
                />
              )}
            </Box>
            {this.state.finished ?
              (this.state.senseboxCreated ?
                <DialogContentText id="alert-dialog-description" style={{ "padding": "10px" }}>
                  {createCopy["finished"]} <br></br>{this.state.id}<br></br>
                  {createCopy["senseboxCreated"]}
                </DialogContentText> :
                <DialogContentText id="alert-dialog-description" style={{ "padding": "10px" }}>
                  {createCopy["finished"]} <br></br>{this.state.id}<br></br>
                  {createCopy["senseboxNotCreated"]}
                </DialogContentText>) :
              <DialogContentText id="alert-dialog-description" style={{ "padding": "10px" }}>
                {this.state.DialogText} <a href="https://wiediversistmeingarten.org/api/image" target="_blank">https://wiediversistmeingarten.org/api/image</a>
              </DialogContentText>}
          </DialogContent>
          <DialogActions>
            <Button component={Link} to="/view" >{createCopy["overview"]}</Button>
            <Button disabled={!this.state.id} onClick={this.startImageAndCheckImage}>{createCopy["createImage"]}</Button>
            <Button disabled={!this.state.downloadReady} onClick={this.startDownload}>{createCopy["download"]}</Button>
            <Button component={Link} to={"/view/station/" + this.state.id}>
              {createCopy["viewStation"]}
            </Button>
          </DialogActions>
        </Dialog>
      </div>
    )
  }
}

CreateStation.contextType = AuthContext;

export default CreateStation